"""One disposable database per test process, including unittest discovery."""
import os
os.environ.pop("KHADIJA_AUTO_CHANNELS",None)
os.environ.pop("KHADIJA_AUTO_DRAFT_IDS",None)
os.environ.pop("KHADIJA_REFERRAL_SITES",None)
os.environ.pop("KHADIJA_AD_ACCOUNTS",None)
os.environ.pop("KHADIJA_CALL_NUMBERS",None)
os.environ.pop("KHADIJA_JOBBER_OAUTH",None)
for key in ("TWILIO_API_KEY_SID","TWILIO_API_KEY_SECRET","TWILIO_AUTH_TOKEN"):
    os.environ.pop(key,None)
os.environ.pop("KHADIJA_JOBBER",None)
os.environ.pop("KHADIJA_HOSTED_AI",None)
for flag in ("KHADIJA_LIVE_EMAIL","KHADIJA_SMS","KHADIJA_CHECKOUT"):
    os.environ.pop(flag,None)
import sys
import tempfile
from pathlib import Path
from urllib.parse import urlsplit

if "app" in sys.modules:
    raise RuntimeError("Run tests in a fresh Python process before importing app.")
tmp = tempfile.TemporaryDirectory()
target = os.environ.get("TEST_DATABASE_URL")
if target:
    url = urlsplit(target)
    if (url.scheme not in ("postgres","postgresql") or url.hostname not in ("localhost","127.0.0.1")
            or url.path != "/khadija_automated_test" or url.query or url.fragment
            or os.environ.get("KHADIJA_ALLOW_TEST_RESET") != "yes"):
        raise RuntimeError("Only explicitly opted-in local khadija_automated_test is allowed.")
    os.environ["DATABASE_URL"] = target
else:
    os.environ.pop("DATABASE_URL",None)
    os.environ["KHADIJA_DB"] = str(Path(tmp.name)/"test.db")
os.environ.pop("KHADIJA_DASH",None)
import app as srv
