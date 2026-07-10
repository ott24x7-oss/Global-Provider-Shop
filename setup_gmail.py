"""
setup_gmail.py — Run this ONCE to authorize Gmail access.
Run: python setup_gmail.py
A browser will open → login with your Gmail (e.g. online.globalprovidershop@gmail.com) → Allow
token.json will be saved automatically.
"""

from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow
from googleapiclient.discovery import build
import os

SCOPES = ["https://www.googleapis.com/auth/gmail.readonly"]

def setup():
    creds = None

    if os.path.exists("token.json"):
        creds = Credentials.from_authorized_user_file("token.json", SCOPES)

    if not creds or not creds.valid:
        if creds and creds.expired and creds.refresh_token:
            creds.refresh(Request())
        else:
            if not os.path.exists("credentials.json"):
                print("❌ credentials.json not found!")
                print("   Download it from Google Cloud Console and place in this folder.")
                return
            flow = InstalledAppFlow.from_client_secrets_file("credentials.json", SCOPES)
            # open_browser=True forces browser to open
            creds = flow.run_local_server(port=8080, open_browser=True)

        with open("token.json", "w") as f:
            f.write(creds.to_json())
        print("✅ token.json saved successfully!")

    # Test the connection
    try:
        service = build("gmail", "v1", credentials=creds)
        profile = service.users().getProfile(userId="me").execute()
        print(f"✅ Gmail connected: {profile['emailAddress']}")
        print(f"✅ Total messages: {profile['messagesTotal']}")
        print("\n🎉 Setup complete! You can now run: python bot.py")
    except Exception as e:
        print(f"❌ Gmail test failed: {e}")

if __name__ == "__main__":
    setup()
