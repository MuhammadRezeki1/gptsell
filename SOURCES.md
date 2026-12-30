# Reference and decisions (checked 30 December 2026)

- Telegram API terms https://core.telegram.org/api/terms — client authorization, user consent and restrictions on AI scraping. This collector is deterministic business metadata parsing, not AI training. Follow platform terms, source-owner permission and access boundaries.
- Telegram application credentials https://core.telegram.org/api/obtaining_api_id — obtain own api_id/api_hash; platform monitors abuse, flooding/spam prohibited.
- Telegram bot-to-bot https://core.telegram.org/api/bots/bot-to-bot — private communication requires enablement on both bots; not a promise that a menu designed for people works identically for a bot.
- Telegram bot buttons https://core.telegram.org/api/bots/buttons — user client interactions; only manually verified view-only actions in allowlist.
- Telethon client reference https://docs.telethon.dev/en/stable/modules/client.html — qr_login(), session authorization and message access. No live tests were conducted; pin and verify actual SDK API at implementation.
- Telethon errors https://docs.telethon.dev/en/stable/concepts/errors.html — FloodWaitError and auth errors, honour wait.
- Telegram Stars https://core.telegram.org/bots/payments-stars — digital sales through bots use Stars; invoice, precheckout, successful payment, refunds.
- Bot API https://core.telegram.org/bots/api — official event schemas and calls.
- OpenAI terms https://openai.com/policies/terms-of-use/ — restrictions on sharing credentials and selling/distributing services. Official branding on supplier's menu alone is no evidence of authorization.
- OpenAI account sharing https://help.openai.com/en/articles/10471989-openai-account-sharing-policy — account is intended for the individual who created it.
- Saweria terms https://saweria.co/terms and webhook https://saweria.co/docs/webhook — creator-support platform and signed HTTP webhook; checkout approval not presumed. Excluded from active Telegram digital payment route.
- User's screenshots: supplier catalogue/detail and dashboard visual inspiration. One screenshot showed 15 stock and Rp235,000 each of one item at that time. No supplier bot access or account authentication was attempted.

Assumptions to confirm: real peer ID, menu mapping, supplier permission/volume, allowed commercial product type and distribution rights, operator SLA, hosting and budget. No exact proprietary design reproduction; original dashboard direction only.
