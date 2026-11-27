# tempmail-nl

Test inboxes for your e2e tests: create an inbox, wait for the mail, assert on links and codes, check the
deliverability score. Python 3.9+, standard library only. Docs: https://tempmail.nl/docs/api

```sh
pip install tempmail-nl
export TEMPMAIL_API_KEY=...
```

```python
from tempmail_nl import Tempmail, expect_mail, expect_report

tm = Tempmail()
with tm.create_inbox() as inbox:          # deleted afterwards
    signup(inbox.address)
    mail = inbox.wait_for_message(subject="Confirm", timeout=60)
    code = expect_mail(mail).to_have_code(6)
    expect_report(tm.get_report(mail["id"])).to_score_at_least(8)
```

MIT licensed, by Elayne B.V.
