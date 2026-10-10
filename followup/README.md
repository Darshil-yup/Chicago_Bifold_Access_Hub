# Customer follow-up page

Everything a customer sees from a quote follow-up email lives here.

| Path | What it is |
|---|---|
| `email_layout.html` | The look of the email (logo, colours, layout). Edit freely; placeholders are listed at the top of the file. |
| `preview.py` | `python followup\preview.py` writes `preview.html` so you can check an edit in a browser. |
| `site/` | **The hosted answer page** (Netlify): the page, two small functions, and their tests. This is what customers use. |
| `build_site.py` | Regenerates `site/options.json` from the Hub's answer list. Run it whenever answers change in `mailer/quote_response.py` (a test fails if you forget). |
| `app.py`, `run.bat` | The older way: a tiny local web app that must be exposed through a tunnel. Kept as a fallback; not needed with the hosted page. |

The wording of the email (greeting, paragraphs, sign-off) is the **template text** edited on the Hub's Email tab. This folder controls how it looks.

## How the hosted page works

```
customer's email  ->  https://chicago-bifold-followup.netlify.app/notifications/quote/<token>?o=3
                      page checks the link, customer confirms  ->  answer stored on Netlify
Hub PC  --(outbound, every ~60 s, Bearer key)-->  collects stored answers, applies them, tells the page to delete them
```

* The Hub PC is never reachable from the internet.
* Links are signed with `FOLLOWUP_SECRET` (a key used for nothing else). The page verifies the signature and expiry; the Hub applies the answer exactly as before (stop, pause, remind later, unsubscribe) and emails the staff alert.
* An answer is applied once even if an acknowledgement is lost.

### Settings (Hub `hub.env`, same values the site has)

| Variable | Meaning |
|---|---|
| `FOLLOWUP_SECRET` | Signs and verifies answer links. Must equal the site's `FOLLOWUP_SECRET`. |
| `FOLLOWUP_PULL_KEY` | Lets the Hub collect answers. Must equal the site's `FOLLOWUP_PULL_KEY`. |
| `FOLLOWUP_PULL_SECONDS` | How often the Hub collects (default 60). |

Then set **Customer follow-up page address** on the Hub console (Users tab). Without both variables the Hub's links will not verify on the hosted page, and the console says "not set up".

## Deploying the page

```
cd followup\site
npm install
npm test                      # token checks
netlify deploy --prod --build --skip-functions-cache
```

`--skip-functions-cache` matters after changing environment variables: Netlify otherwise reuses the previous function bundles and the new values never reach them. Set the variables with `--secret --scope builds functions runtime --context production`.

To use a company address (for example `followup.chicagobifold.com`), add it as a custom domain in the Netlify project and have the domain owner add the DNS record Netlify shows. Then change the address in the Hub console. Emails already sent keep pointing at the old address.

## Testing without deploying

`netlify dev --offline` in `site/` serves the page and functions on port 8888 with local storage. Mint a link with
`python -c "import config; config.FOLLOWUP_SECRET='local'; from mailer import quote_response as q; print(q.make_token(1))"` (run from `access-hub`).

## Older tunnel route

`run.bat` starts `app.py` on port 8300; point a tunnel at 8300, never at the Hub's own port. See the history of this file for details.
