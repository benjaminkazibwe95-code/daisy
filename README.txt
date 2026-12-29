STUDIO.KAZI - your brand, your soul

PUT IT ONLINE (all in the browser, no typing commands)

1. NEON: open the studio.kazi project > Auth > Configuration.
   - Copy the "Auth URL".
   - Under Domains, add your site address, for example
     https://studio-kazi.YOURNAME.workers.dev   (no / at the end)
   - Leave "verify email" turned off (the site has no code-entry screen).

2. CLOUDFLARE: your Worker > Settings > Variables and secrets > Add
   Type: Secret    Name: NEON_AUTH_URL    Value: the Auth URL from step 1
   (DATABASE_URL is already there. Leave it.)

3. GITHUB: open your studio-kazi repository > Add file > Upload files.
   Unzip this folder on your laptop, open it, select EVERYTHING inside
   (the public and src folders and the files) and drag it in.
   Press "Commit changes". Cloudflare publishes it by itself.

4. CHECK: visit https://YOUR-SITE/api/health
   You want "ok": true. If not, the note there says what is missing.

5. TRY IT: create an account, sign in, add a photo, copy your link and
   open it on your phone.

WHEN YOU ADD YOUR DOMAIN
   Add it to the Worker in Cloudflare AND to Neon Auth > Domains,
   otherwise sign-in will refuse it.

GOOD TO KNOW
   - The site uses the tables you created in Neon (profiles, sectors,
     works, reactions). On first visit it adds a few columns and four
     "app_" tables. It does not remove anything.
   - Each account gets 1 GB. R2 is free up to 10 GB in total.
     To change the limit add a variable QUOTA_BYTES (number of bytes).
   - Limits: photos 25 MB, videos 500 MB, music 15 MB. Files are stored
     exactly as uploaded. iPhone HEIC photos are not accepted.
   - There is no "forgot password" screen yet.
