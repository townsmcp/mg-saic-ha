#!/usr/bin/env python3
"""Hide personal details in an iSMART app capture before you share it.

    python3 redact.py saic_capture.log saic_capture_redacted.log

(The older form, "python3 redact.py capture.log > redacted.log", still works.)

Hidden: passwords, login and push tokens, email, phone number and account IDs,
the car's VIN (all but the last 4 characters), GPS positions and addresses,
digital key and Bluetooth values, SIM numbers, requests that are still
encrypted (they can be decrypted from the log), and everything the phone sent
to anyone but MG, including which other sites it used.

Kept, because it's what we need: which requests the app made and when, the
commands and the car's readings, the push suffix (the part of deviceId after
###), and how the password was sent (SHA-1, base64...), never the password.

It can't promise to catch everything: read the result before you post it.
"""

import argparse
import ast
import base64
import binascii
import re
import sys
from collections import Counter
from urllib.parse import unquote, unquote_plus

HIDDEN = "[REDACTED]"

# The app's own login header in most regions: the same for every user, and
# already public in the client library.
USUAL_APP_HEADER = "Basic c3dvcmQ6c3dvcmRfc2VjcmV0"

# Header values worth keeping. Every other header's value is hidden, so one we
# haven't met yet can't leak.
SAFE_HEADERS = {
    "accept", "accept-encoding", "accept-language", "app-brand",
    "app-content-encrypted", "app-language-type", "app-send-date", "app-version",
    "access-control-allow-headers", "access-control-allow-methods",
    "access-control-allow-origin", "access-control-request-headers",
    "access-control-request-method", "cache-control", "connection",
    "content-encoding", "content-length", "content-type", "cross-region-binding",
    "date", "errorcode", "errordescription", "errortype", "event-id", "expires",
    "global-app", "host", "message", "method", "origin", "original-content-type",
    "pragma", "region", "server", "tenant-id", "user-agent", "user-type", "vary",
    "x-requested-with",
}  # fmt: skip

# Field names, compared in lower case without "-" and "_".
SECRET = re.compile(
    r".*(token|password|passwd|pwd|secret|apikey|aeskey|privatekey|credential)"
    r"|(vehicle|old|new|control|verify|user)?pin(code|md5)?"
    r"|.*(verifycode|verificationcode|smscode|captcha|otp)"
    r"|keyvalue|keyreference|authorization|bladeauth|(set)?cookie|jti"
    r"|appverificationstring"
)
PERSONAL = re.compile(
    r"(login|user)(id|name|account)|(sub|parent)?account"
    r"|(authorized)?subscriberid|subaccountid|oauthid|uid|avatar|nickname"
    r"|(first|last|real|full|given|family|sur|owner|contact)name"
    r"|(user|contact|home|work|owner)?(mobile|phone|telephone|tel|email|mail)"
    r"(no|num|number|address)?"
    r"|(user)?(birthday|birthdate|dateofbirth|dob)"
    r"|(license|licence|number|vehicle|car)?plate(no|num|number)?"
    r"|(tbox)?(sim|iccid|imsi|imei|msisdn)(no|num|number)?|iccid|imsi|imei"
    r"|(bt|bluetooth|ble|wifi)?mac(address)?|engine(no|num|number)"
    r"|tbox(no|sn|id)|serial(no|number)?"
)
PLACE = re.compile(
    r"(gps|start|end|car|vehicle|home)?(lat|lon|lng|latitude|longitude|altitude)"
    r"|(start|end|home|work|full|formatted|street|car|vehicle)?(address|location|street)"
    r"|street(name|number)|postcode|postalcode|zipcode|city|district|poiname"
    r"|sunrise|sunset"  # to the second, these give a position away
)
# Names that look secret but aren't.
HARMLESS = {"tokentype", "accesstokentype"}

EMPTY = {"", "null", "none", "true", "false", '""', "''"}

FIELD = re.compile(
    r"""(?P<q>["'])(?P<key>[A-Za-z0-9_-]+)(?P=q)(?P<sep>\s*:\s*)
        (?P<value>"(?:[^"\\]|\\.)*"|'(?:[^'\\]|\\.)*'|-?[0-9][0-9.eE+-]*)""",
    re.VERBOSE,
)
# The same inside a string that itself holds JSON: {\"vin\":\"...\"}
NESTED_FIELD = re.compile(
    r'(?P<q>\\")(?P<key>[A-Za-z0-9_-]+)\\"(?P<sep>\s*:\s*)'
    r'(?P<value>\\"[^"\\]*\\"|-?[0-9][0-9.eE+-]*)'
)
PARAM = re.compile(r"(?P<lead>^|[?&\s])(?P<key>[A-Za-z0-9_-]+)=(?P<value>[^&\s'\"]*)", re.M)
LIST_FIELD = re.compile(r'"(?P<key>[A-Za-z0-9_-]+)"\s*:\s*\[(?P<value>[^\[\]{}]*)\]')

EMAIL = re.compile(r"[A-Za-z0-9._+-]+(?:@|%40)[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+")
JWT = re.compile(r"eyJ[\w-]{8,}\.[\w-]+(?:\.[\w-]*)?")
AUTH = re.compile(r"\b(Bearer|Basic)\s+[A-Za-z0-9+/=_.~-]{8,}", re.I)
PUSH_TOKEN = re.compile(r"[\w-]{10,}(?::|%3A)APA91[\w-]+", re.I)
MAC = re.compile(r"\b(?:[0-9A-F]{2}[:-]){5}[0-9A-F]{2}\b", re.I)
VIN = re.compile(
    r"(?<![A-Za-z0-9])(?=[A-HJ-NPR-Z0-9]*[A-HJ-NPR-Z])(?=[A-HJ-NPR-Z0-9]*[0-9])"
    r"[A-HJ-NPR-Z0-9]{17}(?![A-Za-z0-9])"
)
LONG_HEX = re.compile(r"(?<![0-9A-Za-z])[0-9A-Fa-f]{64,}(?![0-9A-Za-z])")

ENTRY = re.compile(r"^\[\d{4}-\d\d-\d\d[ T][\d:.]+Z?\] ?")
RULE = re.compile(r"^(#{20,}|-{20,}|={20,})\s*$")
NOT_MG = re.compile(r"^(?:(?:>>|<<) \[OTHER\]|@@ PUSH-(?:REQUEST|RESPONSE))(?P<rest>.*)")
MG = re.compile(r"^(>> REQUEST|<< RESPONSE)\b")
TUNNEL = re.compile(r"^~~ CONNECT tunnel: (?P<host>[^:\s]+)")
MG_HOST = re.compile(r"(^|\.)(soimt\.com|mgindia\.co\.in)$", re.I)
HEADERS = re.compile(r"^(?P<lead>(?:\[[^\]]+\])?\s*Headers: )(?P<value>\{.*\})\s*$")
URL_HOST = re.compile(r"https?://([^/\s?]+)")


def plain(name):
    return name.lower().replace("-", "").replace("_", "")


class Redactor:
    def __init__(self, keep_app_header=False):
        self.keep_app_header = keep_app_header
        self.hidden = Counter()
        self.known = {}  # exact values to hide wherever else they turn up
        self.unusual_app_header = False

    def hide(self, what, text=HIDDEN):
        self.hidden[what] += 1
        return text

    # -- one value at a time ------------------------------------------------

    def vin(self, value):
        if VIN.fullmatch(value):
            return self.hide("VINs", f"[VIN …{value[-4:]}]")
        return self.hide("VINs")

    def password(self, value):
        """How it was sent matters; what it was doesn't."""
        value = unquote(value)
        if re.fullmatch(r"[0-9a-fA-F]{40}", value):
            kind = "SHA-1"
        elif re.fullmatch(r"[0-9a-fA-F]{32}", value):
            kind = "MD5"
        elif re.fullmatch(r"[0-9a-fA-F]{64}", value):
            kind = "SHA-256"
        else:
            kind = "not a hash"
            try:
                text = base64.b64decode(value, validate=True).decode("utf-8")
                if text.isprintable():
                    kind = "base64"
            except (binascii.Error, ValueError):
                pass
        return self.hide("passwords", f"[REDACTED: {kind}]")

    def device_id(self, value):
        """Hide the push token, keep the app's suffix."""
        _, marks, suffix = unquote(value).rpartition("###")
        if marks and re.fullmatch(r"[A-Za-z0-9.]{1,40}", suffix):
            return self.hide("push tokens", f"{HIDDEN}###{suffix}")
        return self.hide("push tokens")

    def app_header(self, value):
        """The app signs in with its own fixed header before the user does."""
        if value.strip() == USUAL_APP_HEADER:
            return value
        if value.lower().startswith("basic "):
            self.unusual_app_header = True
            if self.keep_app_header:
                return value
        return self.hide("login tokens")

    def named(self, name, value):
        """The value to write for a field called ``name``, or None to keep it."""
        key = plain(name)
        if value.strip().lower() in EMPTY or value.startswith(("[REDACTED", "[VIN")):
            return None
        if key == "vin":
            return self.vin(value)
        if key == "deviceid":
            return self.device_id(value)
        if key == "authorization":
            return self.app_header(value)
        if key in HARMLESS:
            return None
        if "password" in key or key.endswith("pwd"):
            return self.password(value)
        if SECRET.fullmatch(key):
            return self.hide("login tokens and keys")
        if PERSONAL.fullmatch(key):
            return self.hide("account and personal details")
        if PLACE.fullmatch(key):
            return self.hide("positions and addresses")
        return None

    # -- whole lines --------------------------------------------------------

    def _field(self, match):
        raw = match["value"]
        quoted = raw[0] in "\"'"
        new = self.named(match["key"], raw[1:-1] if quoted else raw)
        if new is None:
            return match[0]
        quote = raw[0] if quoted else match["q"]
        return f"{match['q']}{match['key']}{match['q']}{match['sep']}{quote}{new}{quote}"

    def _nested_field(self, match):
        new = self.named(match["key"], match["value"].replace('\\"', ""))
        if new is None:
            return match[0]
        return f'\\"{match["key"]}\\"{match["sep"]}\\"{new}\\"'

    def _list_field(self, match):
        if not match["value"].strip() or self.named(match["key"], "x" * 8) is None:
            return match[0]
        return f'"{match["key"]}": ["{HIDDEN}"]'

    def _param(self, match):
        new = self.named(match["key"], match["value"])
        if new is None and match["key"] in {"at", "_id"}:  # map position, visitor
            new = self.hide("account and personal details")
        return match[0] if new is None else f"{match['lead']}{match['key']}={new}"

    def _hex(self, match):
        if len(match[0]) == 64:
            return self.hide("hashes of emails, phones and VINs")
        return self.hide("bodies still encrypted", f"[REDACTED: {len(match[0])} encrypted characters]")

    def headers(self, line):
        """Rebuild a "Headers: {...}" line from the headers known to be safe."""
        match = HEADERS.match(line)
        if not match:
            return None
        try:
            headers = ast.literal_eval(match["value"])
        except (ValueError, SyntaxError):
            return None
        for name, value in headers.items():
            if name.lower() == "authorization":
                headers[name] = self.app_header(str(value))
            elif name.lower() not in SAFE_HEADERS and str(value).strip():
                headers[name] = HIDDEN
                if plain(name) in {"bladeauth", "cookie", "setcookie"}:
                    self.hidden["login tokens and keys"] += 1
        return f"{match['lead']}{headers!r}"

    def text(self, text):
        if self.known:
            text = self._known_pattern.sub(lambda m: self.known[m[0].lower()], text)
        text = FIELD.sub(self._field, text)
        text = NESTED_FIELD.sub(self._nested_field, text)
        text = LIST_FIELD.sub(self._list_field, text)
        text = PARAM.sub(self._param, text)
        text = JWT.sub(lambda m: self.hide("login tokens and keys"), text)
        text = PUSH_TOKEN.sub(lambda m: self.hide("push tokens"), text)
        text = AUTH.sub(lambda m: self.app_header(m[0]), text)
        text = EMAIL.sub(lambda m: self.hide("account and personal details"), text)
        text = MAC.sub(lambda m: self.hide("account and personal details"), text)
        text = VIN.sub(lambda m: self.vin(m[0]), text)
        return LONG_HEX.sub(self._hex, text)

    def learn(self, text):
        """Collect this account's own names, IDs and VINs, so they're hidden
        inside ordinary text too, where nothing marks them."""
        found = {}
        pairs = [(m["key"], m["value"].strip("\"'")) for m in FIELD.finditer(text)]
        pairs += [
            (m["key"], m["value"].replace('\\"', "")) for m in NESTED_FIELD.finditer(text)
        ]
        pairs += [(m["key"], unquote_plus(m["value"])) for m in PARAM.finditer(text)]
        for name, value in pairs:
            key = plain(name)
            if len(value) < 6 or value.lower() in EMPTY or value.startswith("["):
                continue
            if key == "vin" and VIN.fullmatch(value):
                found[value.lower()] = f"[VIN …{value[-4:]}]"
            elif PERSONAL.fullmatch(key):
                found[value.lower()] = HIDDEN
        self.known = found
        if found:
            self._known_pattern = re.compile(
                r"(?<![A-Za-z0-9])(?:"
                + "|".join(re.escape(v) for v in sorted(found, key=len, reverse=True))
                + r")(?![A-Za-z0-9])",
                re.I,
            )

    def redact(self, text):
        self.learn(text)
        out = []
        block = []  # consecutive lines of MG traffic, handled together
        elsewhere = False

        def flush():
            if block:
                out.append(self.text("\n".join(block)))
                block.clear()

        for line in text.splitlines():
            body = ENTRY.sub("", line)
            other = NOT_MG.match(body)
            host = URL_HOST.search(other["rest"]) if other else TUNNEL.match(body)
            if host and MG_HOST.search(host[1].split(":")[0]):
                other = None  # MG after all: older capture scripts mislabel it
                elsewhere = False
            elif other or host:
                flush()
                elsewhere = bool(other)
                self.hidden["requests to other companies"] += 1
                out.append("[REDACTED: not a request to MG]")
                continue
            if elsewhere:
                starts_new = RULE.match(body) or MG.match(body)
                if not (starts_new or (line != body and not body.strip())):
                    continue
                elsewhere = False
            safe = self.headers(line)
            block.append(line if safe is None else safe)
        flush()
        return "\n".join(out) + ("\n" if text.endswith("\n") else "")


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Hide personal details in an iSMART app capture before you share it."
    )
    parser.add_argument("capture", help="the log to read (it isn't changed)")
    parser.add_argument("output", nargs="?", help="where to write the safe copy")
    parser.add_argument(
        "--keep-app-header",
        action="store_true",
        help="leave the app's own login header visible. Only when the maintainer "
        "asks for it, and then send the result privately",
    )
    args = parser.parse_args(argv)
    if args.output and args.output == args.capture:
        parser.error("choose a different name for the safe copy")

    with open(args.capture, "rb") as f:
        raw = f.read()
    # PowerShell's ">" writes UTF-16.
    wide = raw.startswith((b"\xff\xfe", b"\xfe\xff"))
    text = raw.decode("utf-16" if wide else "utf-8-sig", errors="replace")

    redactor = Redactor(keep_app_header=args.keep_app_header)
    clean = redactor.redact(text)
    if args.output:
        with open(args.output, "w", encoding="utf-8") as f:
            f.write(clean)
    else:
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stdout.write(clean)

    say = lambda message: print(message, file=sys.stderr)  # noqa: E731
    say("Hidden:" if redactor.hidden else "Nothing to hide was found. Is this the right file?")
    for what, count in redactor.hidden.most_common():
        say(f"  {count:5}  {what}")
    if redactor.unusual_app_header:
        say(
            "\nThis app signs in with its own login header, which is useful to us. It's "
            + ("still in the result, so send that privately, don't post it."
               if args.keep_app_header else "hidden too. Please mention it when you post.")
        )
    say("\nPlease read through the result before you post it.")


if __name__ == "__main__":
    main()
