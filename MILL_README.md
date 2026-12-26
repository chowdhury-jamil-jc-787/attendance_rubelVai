# Rice Mill: install and start

## Install
1. Make a fresh database backup: `python backup_database.py`
2. Copy everything from this zip over your present project folder. Your `.git`, `media` and `venv` folders stay as they are.
3. `python manage.py migrate mill` (needed: this version adds new tables and columns; use `migrate mill`, not plain `migrate`)
4. Try it on your computer: `python manage.py runserver`
5. Before you push to `main`, `PORT` in `config/settings.py` must be `3306`. The push deploys the live site.

## First start of a company
1. Companies > the company opens the Rice Mill by itself. A new company asks for the first day of the books.
2. Settings: godowns, products, customers and suppliers, opening balance, opening stock.
3. Settings > Company and rules > Users and access: give each person a role.

## Remove test entries before the real start (never after it)
`python manage.py migrate mill zero`, then `python manage.py migrate mill`, then prepare the company again.
This deletes every rice mill entry of every company. Products, suppliers, attendance and salary stay.

## Roles (Users and access > role > Rice Mill)
- Staff: view, create, edit. They see Dashboard, Purchase, Production, Sale, Cash and Stock.
- Admin: also delete. Adds Reports, Day End and Settings.

## Rules
- Save changes stock and dues at once. If one rule fails, nothing is saved.
- 1 mon = 40 kg. Stock cost is the average cost.
- Purchase: vehicle rent and load/unload are added to the supplier's bill and to the paddy cost.
- Sale: vehicle rent and load/unload are added to the customer's bill.
- Production: by-product value is taken off the paddy cost; the rest is the rice cost.
- An entry can be changed until Day End. After that only an admin can cancel it.
- "Credit" and "Paid" in the lists mean the money on the memo day. Later payments are in Reports > Dues.

## For the developer
- Bangla words: `mill/words.py`. Only `mill/posting.py` writes stock or money.
- Tests: `python manage.py test mill`
