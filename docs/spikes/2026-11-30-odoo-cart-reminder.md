# Odoo 19 Community abandoned-cart reminder: consent, offer, frequency

Issue: #213. Question: what does Odoo's built-in reminder check before it emails a customer? Fact row: `F-111`.

## Method

- **Source:** `website_sale` in the pinned image (`odoo:19.0`, server 19.0-20261015): `website._send_abandoned_cart_email`, `sale_order._filter_can_send_abandoned_cart_mail`, and the default template.
- **Behavior:** a throwaway Odoo from the same pinned image, with its own PostgreSQL and Mailpit on a Docker network with no internet access (`--internal`). Modules: `website_sale`, `website_sale_loyalty`, `website_sale_mass_mailing`, demo data. All customers were synthetic (`example.test`). Everything was deleted afterwards. The project's own stacks were not used.
- The reminder was switched on, and its activation time was moved back so the test carts qualify.

## Result

| Question | Source | Observed (7 emails delivered to the test server) |
| :-- | :-- | :-- |
| On by default? | No: `send_abandoned_cart_email` is False. This is an admin setting, not customer consent. | False |
| Checks the mail blacklist? | No check in the filter, and it uses `template.send_mail`. | **Emailed** the blacklisted address |
| Checks a marketing opt-out? | No check | **Emailed** an address that opted out of a mailing list |
| Adds an offer? | No: the default template has no discount | 0 new coupons; no discount text |
| Once per cart? | Yes: `cart_recovery_email_sent` | A second run sent nothing |
| Limits contact per customer? | No limit per customer | **Two** emails to one customer in one run, and a third after a new cart the same day |
| Waits before sending? | Yes: 10 hours by default | A 2-hour-old cart got no email |
| Skips someone who bought later? | Yes, in the filter | Not tested |
| Unsubscribe link? | None in the template | No text, no `List-Unsubscribe` header |

## Limits

- **Community only.** The image has no Enterprise modules. The official edition table lists Email Marketing, SMS Marketing and eCommerce in both editions, and Marketing Automation, Social Marketing and Subscriptions in Enterprise only (`F-112`). So the paid edition is not only hosting and support. Enterprise behavior was not tested: make no claim about it.
- **Community has other tools.** Email Marketing can exclude blacklisted contacts (`use_exclusion_list`) and is a separate tool that a person sets up. Automation rules (`base_automation`) are in Community too, and could call the reminder. Neither was tested as a cart follow-up.
- Default settings and template only. An admin can edit the template, or use other Odoo tools (marketing automation, mass mailing). Those were not tested.
- One version, one run, and a handful of carts.
- Whether a reminder counts as marketing or as a service message depends on the law that applies (open question Q12). This report makes no legal claim.
- The `website.cart_recovery_mail_template_id` field was empty, but the scheduled job always uses the default template, so an empty field does not stop it.

## Probe

Run with `odoo shell -d <throwaway db> --no-http` in the pinned image:

```python
from datetime import datetime, timedelta
W=env['website'].search([],limit=1); now=datetime.utcnow()
print('RESULT defaults send=',W.send_abandoned_cart_email,'delay_h=',W.cart_abandoned_delay,'template=',bool(W.cart_recovery_mail_template_id))
others=env['website'].search([])-W; others.write({'send_abandoned_cart_email':False})
env['sale.order'].search([('website_id','!=',False),('state','=','draft')]).write({'cart_recovery_email_sent':True})
W.send_abandoned_cart_email=True; env.flush_all()
env.cr.execute("UPDATE website SET send_abandoned_cart_email_activation_time=%s WHERE id=%s",(now-timedelta(days=30),W.id)); env.invalidate_all()
env['ir.mail_server'].search([]).write({'active':False})
env['ir.mail_server'].create({'name':'sink','smtp_host':'throwaway-f111-mail','smtp_port':1025,'smtp_encryption':'none','smtp_authentication':'login','from_filter':False})
prod=env['product.product'].search([('sale_ok','=',True),('list_price','>',100)],limit=1)
def partner(n): return env['res.partner'].create({'name':n,'email':n.lower()+'@example.test'})
def cart(p,hours):
    o=env['sale.order'].create({'partner_id':p.id,'website_id':W.id,'order_line':[(0,0,{'product_id':prod.id,'product_uom_qty':2})]})
    env.flush_all(); env.cr.execute("UPDATE sale_order SET date_order=%s, create_date=%s WHERE id=%s",(now-timedelta(hours=hours),now-timedelta(hours=hours),o.id)); env.invalidate_all(); return o
normal=partner('Normal'); black=partner('Blacklisted'); multi=partner('Multi'); fresh=partner('Fresh'); optout=partner('Optout')
env['mail.blacklist'].create({'email':black.email})
ml=env['mailing.list'].create({'name':'f111'}); ct=env['mailing.contact'].create({'name':'Optout','email':optout.email});
env['mailing.subscription'].create({'contact_id':ct.id,'list_id':ml.id,'opt_out':True})
cart(normal,20); cart(black,20); cart(multi,20); cart(multi,15); cart(fresh,2); cart(optout,20)
coupons0=env['loyalty.card'].search_count([]); env.cr.commit()
def run(label):
    last=env['mail.mail'].sudo().search([],order='id desc',limit=1).id or 0
    W.with_context(lang='en_US')._send_abandoned_cart_email(); env.flush_all()
    mails=env['mail.mail'].sudo().search([('id','>',last)]); pre=[(m.email_to or ','.join(m.recipient_ids.mapped('email')),m.state) for m in mails]
    mails.send(); env.cr.commit(); env.invalidate_all()
    mm=env['mail.mail'].sudo().search([('id','in',mails.ids)])
    print('RESULT',label,'queued=',sorted(pre)); print('RESULT',label,'after_send=',sorted((m.email_to or ','.join(m.recipient_ids.mapped('email')),m.state,m.failure_type or '') for m in mm))
run('run1'); run('run2_same_carts')
cart(normal,12); cart(multi,11); env.cr.commit(); run('run3_new_carts_same_day')
print('RESULT new coupons=',env['loyalty.card'].search_count([])-coupons0)
```
