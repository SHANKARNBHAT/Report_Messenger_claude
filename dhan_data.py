"""
NIFTY and BANKNIFTY option data from Dhan (DhanHQ API v2), for the option chain page
(option_chain_page.py) and the planned ATM option HA strategy; also F&O stocks (stock()).

Credentials, read from the environment (GitHub Actions secrets) or else st.secrets:
  DHAN_CLIENT_ID      always
  DHAN_PIN and        your Dhan PIN and the TOTP secret key (the text under the QR code shown
  DHAN_TOTP_SECRET    when TOTP was set up): with these the access token is made automatically
                      (auth.dhan.co generateAccessToken, valid 24 hours), cached in .dhan_token.json
                      (git-ignored) and made again when Dhan refuses it.
  DHAN_ACCESS_TOKEN   optional: a token made by hand on web.dhan.co (Profile -> Trading & Data
                      APIs), used until it stops working. Needed only without PIN + TOTP secret.
Dhan keeps one token active at a time and makes at most one every 2 minutes, so a new token
from one place (the dashboard, a GitHub run, this PC) ends the others. So the token is shared: whoever
makes one also saves it, encrypted, to dhan/token.json on the auto-trader-data branch (SHARED_FILE),
and the others use that one instead of making their own. A token is made only when the shared one is
refused or expiring; the app (the Option chain page first) makes it at once, while a GitHub run first
waits a moment for a token the app may be making. The encryption key comes from DHAN_CLIENT_ID +
DHAN_PIN + DHAN_TOTP_SECRET, which only you, the app and the Actions secrets have. Saving needs
GITHUB_TOKEN (Streamlit secret, or the workflow's own token) with Contents: write.

  * expiries()            the index's option expiries Dhan lists (YYYY-MM-DD)
  * option_chain(expiry)  every strike's CE and PE: LTP, OI, volume, IV, greeks, security id
  * candles(security_id)  intraday candles of one option contract (today's included)
  * atm_candles(side)     past candles of the rolling ATM CE / PE (Dhan's expired-options
                          data: the strike follows the index, so no contract list is needed)

Dhan allows one option chain request every 3 seconds; callers cache (the page does).
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import json
import os
import re
import struct
import time
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

import requests

try:  # trust the Windows certificate store too (antivirus HTTPS scanning, e.g. Norton, on the home PC)
    import truststore

    truststore.inject_into_ssl()
except ImportError:
    pass

API = "https://api.dhan.co/v2"
IST = ZoneInfo("Asia/Kolkata")
# BANKNIFTY has monthly expiries only (NSE stopped its weekly ones in Nov 2024).
NIFTY = {"name": "NIFTY", "id": 13, "segment": "IDX_I", "step": 50, "expiry_flag": "WEEK", "instrument": "OPTIDX"}
BANKNIFTY = {"name": "BANKNIFTY", "id": 25, "segment": "IDX_I", "step": 100, "expiry_flag": "MONTH",
             "instrument": "OPTIDX"}
INDICES = {i["name"]: i for i in (NIFTY, BANKNIFTY)}
# Strikes out of the money OPT ATM HA (and its SELL mirror) trades, by underlying: it reads the option's own Heikin
# Ashi candles. The RSI strategies (OPT RSI, OPT RSI X: triggered by the index) always trade the ATM (9 Dec 2026).
# CE: ATM + n steps, PE: ATM - n steps. These are the defaults: the Auto Options Buying page sets each index's
# (saved in the account as "otm_steps", put in here by each Auto trader run). BANKNIFTY 2 (3 Dec 2026: its ATM
# premium swings too much). The HA CE / PE alerts stay on the ATM.
OTM_STEPS = {"NIFTY": 0, "BANKNIFTY": 2}
MAX_OTM = 5


def leg_strike(atm: float, side: str, underlying: dict) -> float:
    """The strike the strategies buy on `side` ("CE" / "PE"): the ATM, or OTM_STEPS strikes out of the money."""
    n = OTM_STEPS.get(underlying.get("name"), 0)
    return atm + n * underlying["step"] * (1 if side.upper() == "CE" else -1)


def stock(name: str, security_id: int, step: float) -> dict:
    """An F&O stock as an underlying: its NSE equity security id on Dhan and its regular strike
    interval (both from strike_steps.json). Stock options expire monthly."""
    return {"name": name, "id": int(security_id), "segment": "NSE_EQ", "step": step,
            "expiry_flag": "MONTH", "instrument": "OPTSTK"}
TIMEOUT = 15


# Kept when the app reloads this module (report_app._reload_changed): a new class would no longer match the
# `except dhan_data.DhanError` of modules holding the old one, and the error would crash the page.
if "DhanError" not in globals():
    class DhanError(RuntimeError):
        pass


AUTH = "https://auth.dhan.co/app/generateAccessToken"
TOKEN_CACHE = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".dhan_token.json")
AUTH_ERRORS = re.compile(r"\b(dh-901|807|808|809)\b|invalid token|token expired|token invalid|"
                         r"access token|authentication failed")
_token: dict = {}  # this process's token: {"token": str, "expires": epoch seconds}
# The token shared by the app, the PC and the GitHub runs (see the module notes).
SHARED_REPO = os.environ.get("GITHUB_REPOSITORY") or "SHANKARNBHAT/Report_Messenger_Claude"
SHARED_FILE = "dhan/token.json"
SHARED_BRANCH = "auto-trader-data"
ON_GITHUB = os.environ.get("GITHUB_ACTIONS") == "true"
# After Dhan refuses to make a token ("Too many attempts", "2 minutes"), no new try for this long:
# every page part (chain, charts) asking again only keeps Dhan's lock going.
RENEW_PAUSE = 180
_renew_failed: dict = {}  # {"at": epoch seconds, "message": str} of the last refused try


def secret(name: str) -> str:
    """A setting from the environment, else Streamlit secrets ("" when missing)."""
    value = os.environ.get(name, "")
    if not value:
        try:
            import streamlit as st

            value = str(st.secrets.get(name, ""))
        except Exception:  # no Streamlit, or no secrets file
            pass
    return value.strip()


def totp(key: str, at: float | None = None, digits: int = 6, step: int = 30) -> str:
    """The current RFC 6238 TOTP code for a base32 secret key (what the authenticator app shows)."""
    key = key.replace(" ", "").upper()
    raw = base64.b32decode(key + "=" * (-len(key) % 8))
    counter = int((time.time() if at is None else at) // step)
    mac = hmac.new(raw, struct.pack(">Q", counter), hashlib.sha1).digest()
    offset = mac[-1] & 0x0F
    code = (struct.unpack(">I", mac[offset:offset + 4])[0] & 0x7FFFFFFF) % 10 ** digits
    return str(code).zfill(digits)


def can_make_token() -> bool:
    return bool(secret("DHAN_CLIENT_ID") and secret("DHAN_PIN") and secret("DHAN_TOTP_SECRET"))


def _expiry_epoch(text: str | None) -> float:
    try:
        return datetime.fromisoformat(str(text)).replace(tzinfo=IST).timestamp()
    except ValueError:
        return time.time() + 23 * 3600


def renew_wait() -> int:
    """Seconds until a new token may be asked for again after Dhan refused one (0: no wait)."""
    return max(0, int(_renew_failed.get("at", 0) + RENEW_PAUSE - time.time())) if _renew_failed else 0


def new_token() -> str:
    """Make a fresh access token with the client id, PIN and the current TOTP code, and cache it."""
    client, pin, key = secret("DHAN_CLIENT_ID"), secret("DHAN_PIN"), secret("DHAN_TOTP_SECRET")
    if not (client and pin and key):
        raise DhanError("The data feed's login secrets are needed to make a token.")
    wait = _renew_failed.get("at", 0) + RENEW_PAUSE - time.time()
    if wait > 0:
        shared = _shared_token()  # made elsewhere in the meantime?
        if shared:
            return shared
        raise DhanError(f"{_renew_failed['message']} Next try in about {int(wait // 60) + 1} min "
                        f"(the page waits, so as not to keep the feed's lock on).")
    try:
        code = totp(key)
    except (ValueError, binascii.Error) as e:
        raise DhanError("The data feed's TOTP secret is not a valid TOTP key (the letters and digits "
                        "shown under the QR code).") from e
    try:
        reply = requests.post(AUTH, params={"dhanClientId": client, "pin": pin, "totp": code},
                              headers={"Accept": "application/json"}, timeout=TIMEOUT)
    except requests.RequestException as e:
        raise DhanError(f"The data feed login did not answer: {e}") from e
    try:
        data = reply.json()
    except ValueError:
        data = {}
    token = data.get("accessToken") if isinstance(data, dict) else None
    if reply.status_code != 200 or not token:
        detail = (data.get("message") or data.get("errorMessage") or data.get("remarks") or data) \
            if isinstance(data, dict) and data else reply.text[:200]
        _renew_failed.update(at=time.time(), message=f"The data feed refused a new token: {str(detail).rstrip('.')}.")
        if "2 minutes" in str(detail) or "too many attempts" in str(detail).lower():
            # Made a moment ago somewhere else: that one is shared within a few seconds.
            for _ in range(4):
                shared = _shared_token()
                if shared:
                    return shared
                time.sleep(3)
            if "too many attempts" in str(detail).lower():
                raise DhanError("The data feed is refusing new tokens for a while (Too many attempts: tokens were "
                                "asked for too often). The page tries again in 3 minutes.")
            raise DhanError("The data feed token was just renewed somewhere else (another copy of this app, "
                            "e.g. one running on the PC, or GitHub). The feed keeps one token at a time and "
                            "makes at most one every 2 minutes: refresh in 2 minutes.")
        raise DhanError(f"The data feed did not make a token (check its PIN and TOTP secrets; at most one "
                        f"token every 2 minutes): HTTP {reply.status_code} {detail}")
    _renew_failed.clear()
    _token.clear()
    _token.update(token=token, expires=_expiry_epoch(data.get("expiryTime")))
    try:
        with open(TOKEN_CACHE, "w", encoding="utf-8") as f:
            json.dump(_token, f)
    except OSError:  # read-only disk: the token still lives in this process
        pass
    _save_shared(_token)
    return token


# --- The shared token ------------------------------------------------------------------------
# Encrypted with a key only the Dhan credentials give: an HMAC-SHA256 keystream (counter mode) and an
# HMAC-SHA256 tag, from the standard library only.

def _key() -> bytes:
    material = "|".join(secret(n) for n in ("DHAN_CLIENT_ID", "DHAN_PIN", "DHAN_TOTP_SECRET"))
    return hashlib.sha256(b"dhan-shared-token-v1|" + material.encode()).digest()


def _stream(key: bytes, nonce: bytes, n: int) -> bytes:
    out = b""
    counter = 0
    while len(out) < n:
        out += hmac.new(key, b"enc" + nonce + struct.pack(">Q", counter), hashlib.sha256).digest()
        counter += 1
    return out[:n]


def seal(data: dict) -> dict:
    key, nonce = _key(), os.urandom(16)
    plain = json.dumps(data).encode()
    cipher = bytes(a ^ b for a, b in zip(plain, _stream(key, nonce, len(plain))))
    tag = hmac.new(key, b"mac" + nonce + cipher, hashlib.sha256).digest()
    b64 = lambda b: base64.b64encode(b).decode()
    return {"v": 1, "nonce": b64(nonce), "data": b64(cipher), "tag": b64(tag)}


def unseal(box: dict) -> dict | None:
    """The token a sealed box holds, or None if it was not sealed with these credentials."""
    try:
        key = _key()
        nonce, cipher, tag = (base64.b64decode(box[k]) for k in ("nonce", "data", "tag"))
        if not hmac.compare_digest(tag, hmac.new(key, b"mac" + nonce + cipher, hashlib.sha256).digest()):
            return None
        return json.loads(bytes(a ^ b for a, b in zip(cipher, _stream(key, nonce, len(cipher)))))
    except (KeyError, TypeError, ValueError, binascii.Error):
        return None


def _github_headers() -> dict:
    headers = {"Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28"}
    token = secret("GITHUB_TOKEN")
    if token:
        headers["Authorization"] = f"Bearer {token}"
    return headers


def _shared_url() -> str:
    return f"https://api.github.com/repos/{SHARED_REPO}/contents/{SHARED_FILE}"


def _read_shared() -> tuple[dict | None, str | None]:
    """(the shared token, its file's sha), (None, sha) when it cannot be used, (None, None) when absent."""
    try:
        reply = requests.get(_shared_url(), params={"ref": SHARED_BRANCH}, headers=_github_headers(),
                             timeout=TIMEOUT)
        if reply.status_code != 200:
            return None, None
        meta = reply.json()
        box = json.loads(base64.b64decode(meta.get("content") or ""))
        return unseal(box), meta.get("sha")
    except (requests.RequestException, ValueError, binascii.Error):
        return None, None


def _shared_token() -> str:
    """The shared token if it is still good for 5 minutes (it is then this process's token too), else ""."""
    data, _ = _read_shared()
    if data and data.get("token") and data.get("expires", 0) > time.time() + 300:
        _token.clear()
        _token.update(token=data["token"], expires=data["expires"])
        return data["token"]
    return ""


def _save_shared(token: dict) -> None:
    """Share a newly made token; quietly skipped without a GITHUB_TOKEN that can write."""
    if not secret("GITHUB_TOKEN"):
        return
    made_by = "github" if ON_GITHUB else "app"
    for _ in range(2):  # a second try if the file changed under us
        _, sha = _read_shared()
        body = {"message": f"Dhan token renewed ({made_by})", "branch": SHARED_BRANCH,
                "content": base64.b64encode(json.dumps({**seal(dict(token)), "by": made_by,
                                                         "made": int(time.time())}).encode()).decode()}
        if sha:
            body["sha"] = sha
        try:
            reply = requests.put(_shared_url(), json=body, headers=_github_headers(), timeout=TIMEOUT)
        except requests.RequestException:
            return
        if reply.status_code in (200, 201) or reply.status_code not in (409, 422):
            return


def _cached_token() -> str:
    if not _token:
        try:
            with open(TOKEN_CACHE, encoding="utf-8") as f:
                _token.update(json.load(f))
        except (OSError, ValueError):
            pass
    if _token.get("token") and _token.get("expires", 0) > time.time() + 300:
        return _token["token"]
    return ""


def credentials(fresh: bool = False) -> tuple[str, str]:
    """(client id, access token): the cached token, else DHAN_ACCESS_TOKEN, else a new one made
    with PIN + TOTP. fresh=True skips straight to making a new one."""
    client = secret("DHAN_CLIENT_ID")
    if not client:
        raise DhanError("The data feed is not set up (client id missing).")
    if fresh:
        return client, new_token()
    token = _cached_token() or _shared_token() or secret("DHAN_ACCESS_TOKEN")
    if token:
        return client, token
    if can_make_token():
        return client, new_token()
    raise DhanError("The data feed is not set up (PIN and TOTP secrets, or an access token).")


def post(path: str, body: dict, _retry: bool = True) -> dict:
    client, token = credentials()
    headers = {"access-token": token, "client-id": client,
               "Content-Type": "application/json", "Accept": "application/json"}
    try:
        reply = requests.post(f"{API}{path}", json=body, headers=headers, timeout=TIMEOUT)
    except requests.RequestException as e:
        raise DhanError(f"The data feed did not answer: {e}") from e
    try:
        data = reply.json()
    except ValueError:
        data = {}
    if reply.status_code != 200 or (isinstance(data, dict) and data.get("status") == "failure"):
        detail = (data.get("errorMessage") or data.get("remarks") or data.get("data")) if isinstance(data, dict) else None
        text = f"{detail} {data.get('errorCode', '') if isinstance(data, dict) else ''}".lower()
        if "806" in text or "not subscribed" in text:
            raise DhanError(f"The data feed says its data plan is not active on this account ("
                            f"Trading & Data APIs; then make a new access token): {detail}")
        if reply.status_code == 401 or AUTH_ERRORS.search(text):
            if _retry:
                # Renewed somewhere else? Then the shared token is the new one. A GitHub run gives the
                # app (the Option chain page) a moment to finish renewing first, rather than racing it.
                shared = _shared_token()
                if not shared or shared == token:
                    if ON_GITHUB:
                        time.sleep(5)
                        shared = _shared_token()
                if shared and shared != token:
                    return post(path, body, _retry=False)
                if can_make_token():
                    credentials(fresh=True)
                    return post(path, body, _retry=False)
            raise DhanError(f"The data feed refused the access token (expired? it lasts 24 hours): {detail or reply.text[:200]}")
        if reply.status_code >= 500:
            # Dhan's own server down (502 / 503: often maintenance at night or at weekends): one more try,
            # then a short message, not its HTML error page.
            if _retry:
                time.sleep(2)
                return post(path, body, _retry=False)
            raise DhanError(f"Dhan's server is not answering (HTTP {reply.status_code} on {path}). This is on "
                            "Dhan's side, often maintenance at night or at weekends: try again later.")
        raise DhanError(f"Data feed {path}: HTTP {reply.status_code} {detail or reply.text[:200]}")
    return data


def expiries(underlying: dict = NIFTY) -> list[str]:
    data = post("/optionchain/expirylist", {"UnderlyingScrip": underlying["id"], "UnderlyingSeg": underlying["segment"]})
    return sorted(data.get("data") or [])


def option_chain(expiry: str, underlying: dict = NIFTY) -> tuple[float, list[dict]]:
    """(index price, rows by strike). Each row: strike, then ce_* and pe_* fields (ltp, chg, oi,
    oi_chg, volume, iv, delta, theta, bid, ask, id)."""
    data = post("/optionchain", {"UnderlyingScrip": underlying["id"], "UnderlyingSeg": underlying["segment"],
                                  "Expiry": expiry}).get("data") or {}
    rows = []
    for strike, legs in (data.get("oc") or {}).items():
        row = {"strike": float(strike)}
        for side in ("ce", "pe"):
            leg = (legs or {}).get(side) or {}
            greeks = leg.get("greeks") or {}
            ltp, prev = leg.get("last_price"), leg.get("previous_close_price")
            row |= {
                f"{side}_ltp": ltp,
                f"{side}_chg": round(ltp - prev, 2) if ltp is not None and prev else None,
                f"{side}_oi": leg.get("oi"),
                f"{side}_oi_chg": (leg["oi"] - leg["previous_oi"]) if leg.get("oi") is not None
                                  and leg.get("previous_oi") is not None else None,
                f"{side}_volume": leg.get("volume"),
                f"{side}_iv": leg.get("implied_volatility"),
                f"{side}_delta": greeks.get("delta"),
                f"{side}_theta": greeks.get("theta"),
                f"{side}_gamma": greeks.get("gamma"),
                f"{side}_vega": greeks.get("vega"),
                f"{side}_bid": leg.get("top_bid_price"),
                f"{side}_ask": leg.get("top_ask_price"),
                f"{side}_id": leg.get("security_id"),
            }
        rows.append(row)
    rows.sort(key=lambda r: r["strike"])
    return float(data.get("last_price") or 0), rows


def atm_strike(price: float, underlying: dict = NIFTY) -> float:
    return round(price / underlying["step"]) * underlying["step"]


def _bars(data: dict) -> list[tuple]:
    """(start epoch, open, high, low, close, volume) from Dhan's parallel arrays."""
    keys = ("timestamp", "open", "high", "low", "close", "volume")
    cols = [data.get(k) or [] for k in keys]
    n = min(len(c) for c in cols[:5])
    vols = cols[5] if len(cols[5]) >= n else [0] * n
    return [(int(cols[0][i]), cols[1][i], cols[2][i], cols[3][i], cols[4][i], vols[i]) for i in range(n)]


def candles(security_id: int | str, minutes: int = 15, days: int = 5, instrument: str = "OPTIDX",
            segment: str = "NSE_FNO") -> list[tuple]:
    """Intraday candles of one NSE option contract (or, with segment and instrument, any security:
    underlying_candles), oldest first, from `days` ago up to now."""
    now = datetime.now(IST)
    data = post("/charts/intraday", {
        "securityId": str(security_id), "exchangeSegment": segment, "instrument": instrument,
        "interval": str(minutes), "oi": False,
        "fromDate": (now - timedelta(days=days)).strftime("%Y-%m-%d 09:15:00"),
        "toDate": now.strftime("%Y-%m-%d %H:%M:%S"),
    })
    return _bars(data)


def daily_candles(security_id: int | str, days: int = 200, instrument: str = "EQUITY",
                  segment: str = "NSE_EQ") -> list[tuple]:
    """Daily candles (Dhan's historical data) from `days` ago, oldest first. Today's candle, while the
    market is open, may be missing: daily_with_today adds it."""
    now = datetime.now(IST)
    data = post("/charts/historical", {
        "securityId": str(security_id), "exchangeSegment": segment, "instrument": instrument,
        "expiryCode": 0, "oi": False,
        "fromDate": (now - timedelta(days=days)).strftime("%Y-%m-%d"),
        "toDate": (now + timedelta(days=1)).strftime("%Y-%m-%d"),  # Dhan's toDate is not included
    })
    return _bars(data)


def margin(security_id: int | str, quantity: int, price: float, side: str = "SELL") -> dict:
    """Dhan's margin calculator for an NSE F&O order (product MARGIN, i.e. carry forward): its reply,
    with totalMargin, spanMargin, exposureMargin ... in rupees."""
    data = post("/margincalculator", {
        "dhanClientId": secret("DHAN_CLIENT_ID"), "exchangeSegment": "NSE_FNO", "transactionType": side,
        "quantity": int(quantity), "productType": "MARGIN", "securityId": str(security_id),
        "price": float(price), "triggerPrice": 0,
    })
    return data.get("data", data) if isinstance(data, dict) else {}


def margin_multi(legs: list[dict]) -> dict:
    """Dhan's margin for several NSE F&O legs held together (up to 10), so a hedge's benefit counts: its reply, with
    totalMargin, spanMargin, exposure, hedgeBenefit ... in rupees. Legs: {"security_id", "side" (BUY/SELL), "qty",
    "price"}, product MARGIN (carry forward); the account's own positions and orders are left out."""
    data = post("/margincalculator/multi", {
        "dhanClientId": secret("DHAN_CLIENT_ID"), "includePosition": "false", "includeOrder": "false",
        "scripList": [{"exchangeSegment": "NSE_FNO", "transactionType": leg["side"], "quantity": int(leg["qty"]),
                       "productType": "MARGIN", "securityId": str(leg["security_id"]), "price": float(leg["price"]),
                       "triggerPrice": 0} for leg in legs[:10]],
    })
    return data.get("data", data) if isinstance(data, dict) else {}


def underlying_candles(underlying: dict = NIFTY, minutes: int = 15, days: int = 5) -> list[tuple]:
    """Intraday candles of the index or stock itself (not an option), oldest first."""
    instrument = "INDEX" if underlying["segment"] == "IDX_I" else "EQUITY"
    return candles(underlying["id"], minutes, days, instrument=instrument, segment=underlying["segment"])


def atm_candles(side: str, start: date, end: date, minutes: int = 15, strike: str = "ATM",
                underlying: dict = NIFTY, expiry_flag: str | None = None, expiry_code: int = 1) -> list[tuple]:
    """Past candles of the rolling ATM (or "ATM+1" ...) call (side "CE") or put ("PE"), from
    `start` to `end` (not included), today included. Dhan serves one day a call (its toDate is
    inclusive), so this asks day by day, skipping weekends, a little under its 5 calls a second."""
    out: list[tuple] = []
    day = start
    while day < end:
        if day.weekday() < 5:
            data = post("/charts/rollingoption", {
                "exchangeSegment": "NSE_FNO", "interval": str(minutes), "securityId": str(underlying["id"]),
                "instrument": underlying.get("instrument", "OPTIDX"), "expiryFlag": expiry_flag or underlying["expiry_flag"],
                "expiryCode": str(expiry_code), "strike": strike,
                "drvOptionType": "CALL" if side.upper() == "CE" else "PUT",
                "requiredData": ["open", "high", "low", "close", "volume", "strike", "spot"],
                "fromDate": day.isoformat(), "toDate": day.isoformat(),
            }).get("data") or {}
            out += [b for b in _bars(data.get(side.lower()) or {})
                    if datetime.fromtimestamp(b[0], IST).date() == day]
            time.sleep(0.25)
        day += timedelta(days=1)
    return out


def heikin_ashi(bars: list[tuple]) -> list[dict]:
    """HA candles of (start, open, high, low, close, ...) bars, with the strategy's flags:
    green, and solid (green with no lower wick)."""
    out: list[dict] = []
    for start, open_, high, low, close, *_ in bars:
        ha_close = (open_ + high + low + close) / 4
        ha_open = (open_ + close) / 2 if not out else (out[-1]["open"] + out[-1]["close"]) / 2
        ha_high, ha_low = max(high, ha_open, ha_close), min(low, ha_open, ha_close)
        green = ha_close > ha_open
        out.append({"start": start, "open": ha_open, "high": ha_high, "low": ha_low, "close": ha_close,
                    "green": green, "solid": green and ha_low >= ha_open})
    return out


if __name__ == "__main__":  # python dhan_data.py token: make a token now and check it works
    import sys

    if sys.argv[1:] == ["token"]:
        new_token()
        print("New Dhan token made, valid until",
              datetime.fromtimestamp(_token["expires"], IST).strftime("%d %b %Y %H:%M"), "IST")
        print("NIFTY expiries:", expiries()[:3])
