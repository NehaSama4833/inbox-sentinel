"""
Run this ONCE on your own computer (not in AWS) to get a Gmail refresh token.
It opens your browser, asks you to log in and approve access, then prints
the values you'll store in AWS Secrets Manager.

Before running:
  pip install google-auth-oauthlib --break-system-packages
    (Windows: pip install google-auth-oauthlib)

You also need a client_secret.json file downloaded from Google Cloud Console
(see README.md for exact steps) sitting in the same folder as this script.
"""

from google_auth_oauthlib.flow import InstalledAppFlow

SCOPES = ["https://www.googleapis.com/auth/gmail.readonly"]

flow = InstalledAppFlow.from_client_secrets_file("client_secret.json", SCOPES)
creds = flow.run_local_server(port=0)

print("\n\n===== SAVE THESE VALUES =====")
print("client_id:", creds.client_id)
print("client_secret:", creds.client_secret)
print("refresh_token:", creds.refresh_token)
print("==============================")
print("\nNext: run the aws secretsmanager command from the README using these three values.")
