# Inbox Sentinel

An always-on AI agent. It watches your Gmail on its own, and also has a
web page where you (or anyone you share it with) can drag in a file. Either
way, every new item gets tagged, summarized, checked for urgency, checked
against ongoing threads, and added to a live dashboard.

## What's in this folder

- `lambda/` — the main agent (unchanged from before)
- `gmail_poller/` — checks your Gmail every 5 minutes, feeds new emails to the agent
- `api/` — two small functions that power the web page (get the digest, get an upload link)
- `web/index.html` — the dashboard page itself
- `template.yaml` — the AWS blueprint that creates everything
- `gmail_poller/get_refresh_token.py` — a one-time helper you run on your own computer to connect Gmail

---

## Part 1: Before you deploy — turn on billing alerts
(Skip this if you already did it before.)

1. AWS Console → click your name (top right) → **Billing and Cost Management**
2. Click **Billing preferences**
3. Check **"Receive CloudWatch Billing Alerts"** → **Save**

---

## Part 2: Connect your Gmail (one-time setup)

This part happens in your browser, on Google's site, not AWS.

**Step 1 — Create a Google Cloud project**
1. Go to https://console.cloud.google.com
2. Click the project dropdown at the top → **New Project**
3. Name it anything (e.g. "Inbox Sentinel") → **Create**

**Step 2 — Turn on the Gmail API**
1. In the search bar at the top, type **Gmail API** → click it
2. Click **Enable**

**Step 3 — Set up the consent screen**
1. In the left menu, go to **APIs & Services → OAuth consent screen**
2. Choose **External** → **Create**
3. Fill in an app name (anything), your email for support and developer contact → **Save and Continue** through the remaining screens
4. On the **Test users** screen, click **Add users** and add your own Gmail address → **Save**

**Step 4 — Create your credentials**
1. Go to **APIs & Services → Credentials**
2. Click **Create Credentials → OAuth client ID**
3. Application type: **Desktop app** → name it anything → **Create**
4. Click **Download JSON** — save this file as `client_secret.json` inside your `gmail_poller` folder

**Step 5 — Get your refresh token (runs on your own computer)**
In PowerShell:
```
cd C:\inbox-sentinel\gmail_poller
pip install google-auth-oauthlib
python get_refresh_token.py
```
A browser tab will open asking you to log in and approve access — do that.
Back in PowerShell, you'll see three values printed: `client_id`,
`client_secret`, and `refresh_token`. **Copy all three.**

**Step 6 — Store those values in AWS**
Run this in PowerShell, replacing the placeholders with what you copied:
```
aws secretsmanager create-secret --name inbox-sentinel-gmail-creds --secret-string "{\"client_id\":\"PASTE_HERE\",\"client_secret\":\"PASTE_HERE\",\"refresh_token\":\"PASTE_HERE\"}"
```

That's it — Gmail is connected. The agent will check for new emails every 5
minutes once deployed.

---

## Part 3: Deploy everything

```
cd C:\inbox-sentinel
sam build
sam deploy
```

(If this is your very first deploy ever, use `sam deploy --guided` instead
and answer the questions as before — the new pieces don't add any new
questions.)

When it finishes, look for two lines in the output:
```
ApiUrl:        https://xxxxxxxxxx.execute-api.us-east-1.amazonaws.com
WebsiteUrl:    http://inbox-sentinel-web-xxxxx.s3-website-us-east-1.amazonaws.com
```
**Copy the `ApiUrl` value.**

---

## Part 4: Connect the web page and publish it

**Step 1 — Open `web/index.html`** in Notepad or any text editor

**Step 2 — Find this line near the bottom:**
```
const API_URL = "PASTE_API_URL_HERE";
```
Replace `PASTE_API_URL_HERE` with the `ApiUrl` value you copied, so it looks like:
```
const API_URL = "https://xxxxxxxxxx.execute-api.us-east-1.amazonaws.com";
```
Save the file.

**Step 3 — Upload it to your website bucket**
```
aws s3 cp web\index.html s3://inbox-sentinel-web-<your-account-id>-us-east-1/index.html
```
(Replace `<your-account-id>` — you'll see the exact bucket name in your deploy output as `WebsiteUrl`.)

**Step 4 — Open your dashboard**
Visit the `WebsiteUrl` link from your deploy output in any browser. You should
see the upload box and a live-updating digest. Anyone with this link can use
it the same way — it's a public page, so only share it with people you trust,
since anyone with the link can upload files that your agent will process.

---

## Testing

- **Test the web upload:** drag any text file onto the dashboard page. Within
  a few seconds it should appear in the digest below.
- **Test Gmail:** send yourself a test email, wait up to 5 minutes, then
  refresh the dashboard — it should show up automatically.

## Cost note

Same as before — Lambda, DynamoDB, S3, API Gateway, and EventBridge Scheduler
are all Free Tier friendly for personal use. Bedrock is the only per-use
cost, and it's fractions of a cent per item. Your billing alarm (from Part 1)
will email you if total spend passes your set limit.
