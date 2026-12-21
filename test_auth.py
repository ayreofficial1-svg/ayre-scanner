"""Manual Fyers configuration check. Never print credentials or request OTPs on import."""

import os

from dotenv import load_dotenv


def main():
    load_dotenv()
    for name in ("FYERS_CLIENT_ID", "FYERS_APP_ID", "FYERS_TOTP_KEY", "FYERS_PIN"):
        print(name, "configured" if os.getenv(name, "").strip() else "missing")


if __name__ == "__main__":
    main()

