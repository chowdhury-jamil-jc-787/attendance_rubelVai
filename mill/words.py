"""Bangla words of the Rice Mill pages.

To correct a word, change the right side only. A word that is missing here is
shown in English. Text with {} is a message with a name or number inside.
"""
import re
from decimal import Decimal

from django.utils.translation import get_language

BN = {
    "1": "১", "2": "২", "3": "৩", "4": "৪",
    # menu and pages
    "Rice Mill": "রাইস মিল", "Dashboard": "ড্যাশবোর্ড", "Daily work": "দৈনিক কাজ", "Admin": "অ্যাডমিন", "Purchase": "ক্রয়", "Production": "উৎপাদন",
    "Sale": "বিক্রয়", "Cash": "নগদ", "Stock": "মজুদ", "stock": "মজুদ", "Reports": "রিপোর্ট", "Day End": "দিন শেষ", "Settings": "সেটিংস",
    "Attendance and salary": "হাজিরা ও বেতন", "All companies": "সব কোম্পানি", "Close menu": "মেনু বন্ধ করুন", "Loading": "লোড হচ্ছে",
    # reports and settings tabs
    "Daily report": "দৈনিক রিপোর্ট", "Stock report": "মজুদ রিপোর্ট", "Production report": "উৎপাদন রিপোর্ট", "Dues": "দেনা-পাওনা", "Cash book": "ক্যাশ বই",
    "Profit and loss": "লাভ-ক্ষতি", "Balance sheet": "ব্যালেন্স শিট", "Changed entries": "পরিবর্তিত এন্ট্রি", "All entries": "সব এন্ট্রি",
    "Products": "পণ্য", "Categories": "ক্যাটাগরি", "Customers and suppliers": "ক্রেতা ও সরবরাহকারী", "Godowns": "গুদাম", "Opening balance": "প্রারম্ভিক হিসাব",
    "Opening stock": "প্রারম্ভিক মজুদ", "Company and rules": "কোম্পানি ও নিয়ম",
    # buttons and common words
    "Save": "সেভ করুন", "Save and print": "সেভ ও প্রিন্ট", "Print": "প্রিন্ট", "Search": "খুঁজুন", "Show": "দেখুন", "View": "দেখুন", "See all": "সব দেখুন",
    "Change": "পরিবর্তন", "Remove": "বাদ দিন", "Back": "ফিরে যান", "Next": "পরের পাতা", "Previous": "আগের পাতা", "Page": "পাতা", "Load more": "আরও দেখুন",
    "Yes": "হ্যাঁ", "No, hide it": "না, লুকিয়ে রাখুন", "In use?": "ব্যবহার হবে?", "Hidden": "লুকানো", "Optional": "না দিলেও চলবে", "Action": "কাজ", "Status": "অবস্থা",
    "Name": "নাম", "Type": "ধরন", "Phone": "ফোন", "Address": "ঠিকানা", "Number": "নম্বর", "No.": "নং", "Date": "তারিখ", "From": "শুরু", "To": "শেষ", "By": "কে করেছেন", "by": "এন্ট্রি করেছেন",
    "Note": "নোট", "Total": "মোট", "Amount": "টাকা", "Balance": "ব্যালেন্স", "Balance now": "বর্তমান ব্যালেন্স", "Details": "বিবরণ", "Entry": "এন্ট্রি", "Reason": "কারণ", "Why?": "কারণ লিখুন",
    "Who": "কে", "When": "কখন", "Before": "আগে", "Now": "এখন", "In": "ঢুকেছে", "Out": "বের হয়েছে", "Left": "আছে", "Value": "মূল্য", "Cost": "খরচ", "Due": "বাকি", "Low": "কম",
    "kg": "কেজি", "Kg": "কেজি", "mon": "মণ", "Mon": "মণ", "bag": "বস্তা", "Bags": "বস্তা", "taka": "টাকা", "Taka": "টাকা", "Dr": "পাব", "Cr": "দেব",
    "Saved": "সেভ হয়েছে", "saved.": "সেভ হয়েছে।", "Changed": "পরিবর্তন হয়েছে", "Cancelled": "বাতিল", "Credit": "বাকি", "Paid": "পরিশোধ", "Received": "জমা",
    "All status": "সব অবস্থা", "All types": "সব ধরন", "All godowns": "সব গুদাম", "All accounts": "সব হিসাব",
    "Nothing found": "কিছু পাওয়া যায়নি", "Change the search and try again.": "অন্য নাম বা তারিখ দিয়ে আবার খুঁজুন।", "Press the blue button to make the first entry.": "প্রথম এন্ট্রির জন্য নীল বোতাম চাপুন।",
    # dashboard
    "Cash in hand": "হাতে নগদ", "Stock value": "মজুদের মূল্য", "Stock value at end": "শেষে মজুদের মূল্য", "Customers owe us": "ক্রেতার কাছে পাব", "We owe suppliers": "সরবরাহকারী পাবে",
    "New entry": "নতুন এন্ট্রি", "Today's entries": "আজকের এন্ট্রি", "No entry today": "আজ কোনো এন্ট্রি নেই", "Name / dryer": "নাম / ড্রায়ার",
    "First time? Add products, suppliers and godowns in Settings.": "প্রথমবার? সেটিংসে পণ্য, সরবরাহকারী ও গুদাম যোগ করুন।",
    "Purchases waiting for a rate": "দর বাকি আছে এমন ক্রয়", "Low stock": "মজুদ কম",
    # purchase and sale
    "New purchase": "নতুন ক্রয়", "New sale": "নতুন বিক্রয়", "New production": "নতুন উৎপাদন", "New cash entry": "নতুন নগদ এন্ট্রি",
    "Change purchase": "ক্রয় পরিবর্তন", "Change sale": "বিক্রয় পরিবর্তন", "Change production": "উৎপাদন পরিবর্তন", "Change cash entry": "নগদ এন্ট্রি পরিবর্তন",
    "Paddy and goods bought from suppliers": "সরবরাহকারীর কাছ থেকে কেনা ধান ও মাল", "Rice and goods sold to customers": "ক্রেতার কাছে বিক্রি করা চাল ও মাল",
    "One entry for one dryer slip": "একটি ড্রায়ার স্লিপের জন্য একটি এন্ট্রি", "Money received and paid": "টাকা জমা ও খরচ", "Every entry, newest first": "সব এন্ট্রি, নতুনটি আগে",
    "Search name, memo no. or vehicle": "নাম, মেমো নং বা গাড়ি নং খুঁজুন", "Search dryer no. or entry no.": "ড্রায়ার নং বা এন্ট্রি নং খুঁজুন", "Search name or entry no.": "নাম বা এন্ট্রি নং খুঁজুন",
    "Supplier": "সরবরাহকারী", "Customer": "ক্রেতা", "Supplier name": "সরবরাহকারীর নাম", "Customer name": "ক্রেতার নাম", "Cash customer": "নগদ ক্রেতা", "Type a name or phone": "নাম বা ফোন নম্বর লিখুন",
    "Vehicle no.": "গাড়ি নং", "Paper memo no.": "কাগজের মেমো নং", "Goods": "মাল", "Product": "পণ্য", "Search product": "পণ্য খুঁজুন", "Godown": "গুদাম", "Kg per bag": "প্রতি বস্তা কেজি", "Total kg": "মোট কেজি",
    "Rate": "দর", "Rate per": "দরের একক", "Rate per mon": "প্রতি মণ দর", "Add another product": "আরও পণ্য যোগ করুন", "Check and save": "দেখে সেভ করুন",
    "Rate not agreed yet? Leave it empty and fix it later.": "দর ঠিক হয়নি? খালি রাখুন, পরে দর বসাতে পারবেন।", "Vehicle rent": "গাড়ি ভাড়া", "Load / unload": "লোড / আনলোড", "Discount": "ছাড়",
    "Received now": "এখন পেলাম", "Paid now": "এখন দিলাম", "Customer owes": "ক্রেতার বাকি", "We owe": "আমরা দেব", "They owe us": "আমরা পাব", "No due": "কোনো বাকি নেই", "Fix rate": "দর বসান", "Rate fixing": "দর বসানো", "Rate pending": "দর বাকি",
    "Paddy that came before the rate was agreed": "দর ঠিক হওয়ার আগে যে ধান এসেছে", "No purchase is waiting for a rate": "কোনো ক্রয়ের দর বাকি নেই", "The rate is not fixed yet.": "এখনো দর বসানো হয়নি।",
    # production
    "Dryer": "ড্রায়ার", "Dryer no.": "ড্রায়ার নং", "Dryer slip": "ড্রায়ার স্লিপ", "Dryer slips": "ড্রায়ার স্লিপ", "Unit": "ইউনিট", "Paddy in": "ধান দিলাম", "Paddy in (kg)": "ধান (কেজি)", "Rice out (kg)": "চাল (কেজি)",
    "By-products (kg)": "উপজাত (কেজি)", "Rice %": "চাল %", "Rice and by-products out": "চাল ও উপজাত পেলাম", "Add another paddy": "আরও ধান যোগ করুন", "Add another output": "আরও মাল যোগ করুন",
    "Leave the main rice rate empty. The system finds it from the paddy cost. Write a rate only for bran, khud and other by-products.": "মূল চালের দর খালি রাখুন, ধানের খরচ থেকে নিজে হিসাব হবে। শুধু কুঁড়া, খুদ ও অন্য উপজাতের দর লিখুন।",
    "Total out": "মোট পেলাম", "Husk, dust, moisture": "তুষ, ধুলা, আর্দ্রতা", "Paddy cost": "ধানের খরচ", "Milling cost to add": "ভাঙানোর খরচ যোগ", "By-product value": "উপজাতের মূল্য", "Rice cost": "চালের খরচ",
    "What came out": "কী কী পেলাম", "Paddy used": "যে ধান লেগেছে", "Cost per mon": "প্রতি মণ খরচ",
    # cash
    "Received or paid?": "টাকা পেলেন, না দিলেন?", "Money received": "টাকা পেলাম", "Money paid": "টাকা দিলাম", "Bank transfer": "ব্যাংক লেনদেন", "Who and how much": "কে এবং কত টাকা", "Received from": "কার কাছ থেকে পেলেন",
    "Paid to (person or expense)": "কাকে বা কোন খরচে দিলেন", "Money goes to": "টাকা কোথায় যাবে", "Money comes from": "টাকা কোথা থেকে আসবে", "Cash or bank": "নগদ বা ব্যাংক", "For what": "কী বাবদ",
    # stock
    "Goods in the godowns now": "এখন গুদামে আছে", "Godown transfer": "গুদাম বদল", "Send to godown": "যে গুদামে যাবে", "Move goods from one godown to another": "এক গুদাম থেকে অন্য গুদামে মাল নিন", "Earlier entries": "আগের এন্ট্রি",
    "No stock here": "এখানে মজুদ নেই", "Stock comes in with a purchase, production or opening stock.": "ক্রয়, উৎপাদন বা প্রারম্ভিক মজুদ দিলে মাল আসবে।", "Every movement in kg": "মাল আসা-যাওয়ার হিসাব, কেজিতে",
    "At start": "শুরুতে", "Stock by godown now": "গুদাম অনুযায়ী এখনকার মজুদ",
    # accounts
    "Debit": "ডেবিট", "Credit side": "ক্রেডিট", "Dr = they owe us. Cr = we owe them.": "পাব = তারা আমাদের দেবে। দেব = আমরা তাদের দেব।", "Account entries": "হিসাবের এন্ট্রি", "History": "আগের তথ্য",
    "Day before": "আগের দিন", "Day after": "পরের দিন", "Cash at start": "শুরুতে নগদ", "Cash at end": "শেষে নগদ", "Cash entries": "নগদ এন্ট্রি", "No purchase": "কোনো ক্রয় নেই", "No production": "কোনো উৎপাদন নেই", "No sale": "কোনো বিক্রয় নেই", "No cash entry": "কোনো নগদ এন্ট্রি নেই",
    "Who changed or cancelled an entry": "কে এন্ট্রি পরিবর্তন বা বাতিল করেছেন", "Nothing was changed in these dates": "এই তারিখে কিছু পরিবর্তন হয়নি",
    "Expenses": "খরচ", "Total expenses": "মোট খরচ", "Net profit": "নিট লাভ", "Net loss": "নিট ক্ষতি", "Gross profit": "মোট লাভ", "Less discount": "বাদ ছাড়", "Less cost of goods sold": "বাদ বিক্রি করা মালের খরচ",
    "Vehicle rent and loading taken from customers": "ক্রেতার কাছ থেকে নেওয়া গাড়ি ভাড়া ও লোডিং", "Production profit or loss": "উৎপাদনে লাভ বা ক্ষতি", "Stock difference": "মজুদের পার্থক্য", "Other income": "অন্য আয়", "Milling cost added to rice": "চালে যোগ করা ভাঙানোর খরচ",
    "What we have": "আমাদের আছে", "What we owe": "আমাদের দেনা", "Profit so far": "এ পর্যন্ত লাভ", "Loss so far": "এ পর্যন্ত ক্ষতি", "The two sides do not match. Do not close the day; contact support.": "দুই পাশ মিলছে না। দিন শেষ করবেন না, সাপোর্টে জানান।",
    # day end
    "Check today": "আজকের হিসাব দেখুন", "Number of entries": "এন্ট্রির সংখ্যা", "Cash received": "নগদ জমা", "Cash paid": "নগদ খরচ", "Count the cash box": "ক্যাশ বাক্স গুনুন", "The cash box must have the same amount as Cash in hand.": "ক্যাশ বাক্সের টাকা আর হাতে নগদ সমান হতে হবে।",
    "Accounts, stock and godowns all match.": "হিসাব, মজুদ ও গুদাম সব মিলেছে।", "The books do not match": "হিসাব মিলছে না", "Close the day": "দিন শেষ করুন", "Next working day": "পরের কাজের দিন",
    "After closing, today's entries cannot be changed.": "দিন শেষ করার পর আজকের এন্ট্রি পরিবর্তন করা যাবে না।", "The day was closed. New entries now take this date": "দিন শেষ হয়েছে। নতুন এন্ট্রির তারিখ এখন",
    # settings
    "New product": "নতুন পণ্য", "Change product": "পণ্য পরিবর্তন", "New category": "নতুন ক্যাটাগরি", "Change category": "ক্যাটাগরি পরিবর্তন", "New godown": "নতুন গুদাম", "Change godown": "গুদাম পরিবর্তন", "Add godown": "গুদাম যোগ করুন",
    "New customer, supplier or account": "নতুন ক্রেতা, সরবরাহকারী বা হিসাব", "Change account": "হিসাব পরিবর্তন", "Category": "ক্যাটাগরি", "Warn when below (kg)": "এর কম হলে জানাবে (কেজি)",
    "Change opening balance": "প্রারম্ভিক হিসাব পরিবর্তন", "What each person, bank and cash box had on the first day": "প্রথম দিনে কার কাছে কত ছিল", "Which side?": "কোন দিকে?", "Owes us, or we have it": "আমরা পাব বা আমাদের আছে", "Entered so far": "এ পর্যন্ত দেওয়া হয়েছে", "Owner's capital": "মালিকের মূলধন",
    "No opening balance yet": "এখনো প্রারম্ভিক হিসাব দেওয়া হয়নি", "Start with cash in hand, then banks, customers and suppliers.": "আগে হাতে নগদ, তারপর ব্যাংক, ক্রেতা ও সরবরাহকারী দিন।",
    "Goods already in the godowns on the first day, with their cost": "প্রথম দিনে গুদামে যে মাল ছিল, তার দরসহ", "Total value": "মোট মূল্য", "Rules": "নিয়ম", "Working day": "কাজের দিন", "First day of the books": "হিসাবের প্রথম দিন", "Kg in 1 mon": "১ মণে কত কেজি",
    "Allowed rice rate difference (%)": "চালের দরে কত % পার্থক্য চলবে", "Text under every memo": "প্রতি মেমোর নিচের লেখা", "Settings saved.": "সেটিংস সেভ হয়েছে।", "Company": "কোম্পানি", "Users and access": "ব্যবহারকারী ও অনুমতি", "Company name and logo": "কোম্পানির নাম ও লোগো", "Applications": "অ্যাপ্লিকেশন", "Company page": "কোম্পানির পাতা",
    "Prepare": "তৈরি করুন", "Prepare this company": "এই কোম্পানি তৈরি করুন", "Adds the standard accounts, units and categories. Nothing you already have is removed.": "প্রয়োজনীয় হিসাব, একক ও ক্যাটাগরি যোগ হবে। আপনার আগের কিছু মুছবে না।",
    "Add a godown first. Every bag must be in a godown.": "আগে গুদাম যোগ করুন। প্রতিটি বস্তা কোনো গুদামে থাকতে হবে।", "You are changing an old entry. The old values stay in its history.": "আপনি পুরোনো এন্ট্রি পরিবর্তন করছেন। আগের তথ্য জমা থাকবে।",
    "Cancel entry": "এন্ট্রি বাতিল করুন", "Cancel this entry": "এই এন্ট্রি বাতিল করুন", "Cancel this entry? Stock and dues will go back.": "এন্ট্রি বাতিল করবেন? মজুদ ও বাকি আগের মতো হয়ে যাবে।", "Entry cancelled.": "এন্ট্রি বাতিল হয়েছে।",
    "Not allowed": "অনুমতি নেই", "Your role cannot edit entries.": "এন্ট্রি পরিবর্তনের অনুমতি আপনার নেই।", "Your role does not allow this.": "এই কাজের অনুমতি আপনার নেই।",
    # printed memo
    "Memo": "মেমো", "Challan": "চালান", "Gate pass": "গেট পাস", "Earlier balance": "আগের ব্যালেন্স", "Driver": "ড্রাইভার", "Received by": "গ্রহীতা", "Gate keeper": "গেট কিপার", "In words": "কথায়",
    # standard names made by the system
    "Paddy": "ধান", "Rice": "চাল", "By product": "উপজাত", "Byproduct": "উপজাত", "Empty bag": "খালি বস্তা", "Rate fix": "দর বসানো", "Cash receive": "নগদ জমা", "Cash payment": "নগদ খরচ", "Account transfer": "ব্যাংক লেনদেন",
    "Bank Deposits": "ব্যাংক জমা", "Current Deposits": "চলতি আমানত", "Savings Deposits": "সঞ্চয়ী আমানত", "Fixed Assets": "স্থায়ী সম্পদ", "Permanent Asset": "স্থায়ী সম্পদ", "Lending / Borrowing": "ধার / হাওলাত",
    "Wholesale Customer": "পাইকারি ক্রেতা", "Retail Customer": "খুচরা ক্রেতা", "Cash and Stock": "নগদ ও মজুদ", "Cash in Hand": "হাতে নগদ", "Stock in Godown": "মজুদ পণ্য", "Stock in godown": "মজুদ পণ্য", "Suppliers": "সরবরাহকারী",
    "Employees": "কর্মচারী", "Regular Employee": "নিয়মিত কর্মচারী", "Capital": "মূলধন", "Capital Account": "মূলধন হিসাব", "Bank Loans": "ব্যাংক ঋণ", "CC Loan": "সিসি ঋণ", "General Expense": "সাধারণ খরচ", "Trading Expense": "ব্যবসার খরচ",
    "General Income": "সাধারণ আয়", "Trading Income": "ব্যবসার আয়", "Sales": "বিক্রয়", "Cost of goods sold": "বিক্রি করা মালের খরচ", "Transport charged to customer": "ক্রেতার গাড়ি ভাড়া", "Load / unload charged to customer": "ক্রেতার লোড / আনলোড", "Discount given": "দেওয়া ছাড়",
    "Production profit": "উৎপাদনে লাভ", "Production cost added to rice": "চালে যোগ করা খরচ",
    # messages from the browser
    "Saving": "সেভ হচ্ছে", "Paddy taken from warehouse": "গুদাম থেকে ধান নেওয়া", "Rice and by-products made": "উৎপাদিত চাল ও উপজাত", "Output No.": "আউটপুট নং", "Stock cost": "স্টকের খরচ", "From warehouse": "কোন গুদাম থেকে", "To warehouse": "কোন গুদামে", "Cost rate": "খরচের রেট", "Next: Production Output": "পরের ধাপ: উৎপাদন থেকে পাওয়া", "Add Input": "ইনপুট যোগ করুন", "Add Output": "আউটপুট যোগ করুন", "Inventory": "ইনভেন্টরি", "Production Input": "উৎপাদনে দেওয়া", "Production Output": "উৎপাদন থেকে পাওয়া", "Input No.": "ইনপুট নং", "Bag Qty": "বস্তা সংখ্যা", "Bag Size": "বস্তার ওজন", "Mon Size": "মণের ওজন", "Kg/Pc Qty": "কেজি/পিস পরিমাণ", "Kg/Pc Rate": "কেজি/পিস রেট", "Input list": "ইনপুট তালিকা", "Output list": "আউটপুট তালিকা", "Enter Bag Size.": "বস্তার ওজন দিন।", "Enter Bag Qty to use Bag Rate.": "বস্তা রেট ব্যবহার করতে বস্তা সংখ্যা দিন।", "Not enough stock. Available:": "স্টক যথেষ্ট নেই। আছে:", "Enter Mon Qty to use Mon Rate.": "মণ রেট ব্যবহার করতে মণ পরিমাণ দিন।", "due to us": "পাব", "we owe": "দেব", "After this memo": "এই মেমোর পর", "Nothing found.": "কিছু পাওয়া যায়নি।", "Add new": "নতুন যোগ করুন", "Auto": "নিজে হিসাব হবে", "After saving": "সেভের পর", "From stock": "মজুদ থেকে", "Try again": "আবার চেষ্টা করুন",
    "Purchase from": "কার কাছ থেকে কেনা", "Details": "বিস্তারিত", "Due on this memo": "এই মেমোতে বাকি", "No cash name yet.": "এখনো কোনো নগদ নাম নেই।", "No supplier or customer account yet.": "এখনো কোনো সরবরাহকারী বা ক্রেতার অ্যাকাউন্ট নেই।", "Choose the godown.": "গুদাম বাছাই করুন।", "Select godown": "গুদাম বাছাই করুন", "New cash name": "নতুন নগদ নাম", "No account selected.": "কোনো অ্যাকাউন্ট বাছাই করা হয়নি।", "No name selected.": "কোনো নাম বাছাই করা হয়নি।", "Current balance": "বর্তমান ব্যালেন্স", "Update Product": "পণ্য আপডেট করুন", "Press Update Product or Cancel first.": "আগে পণ্য আপডেট করুন অথবা বাতিল করুন।", "Account no.": "অ্যাকাউন্ট নম্বর", "Manual account no.": "ম্যানুয়াল অ্যাকাউন্ট নম্বর", "Main head": "প্রধান খাত", "Sub head": "উপ খাত", "Father / proprietor": "পিতা / মালিক", "Opening balance": "শুরুর ব্যালেন্স", "New name. It will be saved with this memo.": "নতুন নাম। এই মেমোর সাথে সেভ হবে।", "Sell to": "কার কাছে বিক্রি", "Account": "অ্যাকাউন্ট", "Contact no.": "মোবাইল নম্বর", "New account": "নতুন অ্যাকাউন্ট", "Create account": "অ্যাকাউন্ট তৈরি করুন", "Bag qty": "বস্তার সংখ্যা", "Mon qty": "মণ পরিমাণ", "Unit qty": "পরিমাণ", "Bag rate": "বস্তার দর", "Mon rate": "মণ দর", "Unit rate": "একক দর", "Product comment": "পণ্যের মন্তব্য", "Clear": "মুছুন", "Add Product": "পণ্য যোগ করুন", "Purchase list": "ক্রয় তালিকা", "Sales list": "বিক্রয় তালিকা", "SL": "ক্রমিক", "Memo value": "মেমো মূল্য", "Manual memo no.": "ম্যানুয়াল মেমো নং", "Rent advance": "ভাড়ার অগ্রিম", "Memo total": "মোট মেমো মূল্য", "No product added yet.": "এখনো কোনো পণ্য যোগ হয়নি।", "Choose the product.": "পণ্য বাছাই করুন।", "Enter the quantity.": "পরিমাণ লিখুন।", "Press Add Product first, or Clear it.": "আগে পণ্য যোগ করুন, অথবা মুছুন।",
    "Stay here": "এখানেই থাকুন", "Leave page": "চলে যান", "Leave this page?": "এই পাতা ছেড়ে যাবেন?", "This entry is not saved. If you leave, it will be lost.": "এই এন্ট্রি সেভ হয়নি। চলে গেলে মুছে যাবে।",
    "Cash memo: full payment": "নগদ মেমো: পুরো টাকা পরিশোধ", "No connection. Your entry is still on the screen; press Save again.": "ইন্টারনেট নেই। এন্ট্রি স্ক্রিনে আছে, আবার সেভ চাপুন।",
    "Your session ended or your role does not allow this.": "আবার লগইন করুন, অথবা এই কাজের অনুমতি আপনার নেই।", "The server could not save this. Press Save again.": "সেভ হয়নি। আবার সেভ চাপুন।",
    "Save anyway and keep the difference as production profit or loss?": "তবু সেভ করবেন? পার্থক্যটি উৎপাদনের লাভ বা ক্ষতি হিসেবে থাকবে।",
    # messages when an entry cannot be saved
    "{}: enter the weight in kg, or bags with bag size.": "{}: কেজি লিখুন, অথবা বস্তা ও প্রতি বস্তার কেজি লিখুন।", "{}: rate cannot be negative.": "{}: দর শূন্যের কম হতে পারে না।", "{}: a bag rate needs the number of bags.": "{}: বস্তা দরের জন্য বস্তার সংখ্যা লিখুন।",
    "Not enough stock: {} in {} has {} kg, but this entry needs {} kg.": "মজুদ কম: {} {}-এ আছে {} কেজি, কিন্তু লাগবে {} কেজি।", "This entry cannot be changed: part of {} was already sold or used.": "এই এন্ট্রি পরিবর্তন করা যাবে না: {} এর কিছু অংশ আগেই বিক্রি বা ব্যবহার হয়েছে।",
    "This change is not possible: {} in {} would be {} kg short, because it was already sold or used.": "এই পরিবর্তন সম্ভব নয়: {} {}-এ {} কেজি কম পড়বে, কারণ আগেই বিক্রি বা ব্যবহার হয়েছে।",
    "Please open the form again.": "ফর্মটি আবার খুলুন।", "The form could not be read. Open it again.": "ফর্মটি আবার খুলুন।", "Enter an amount greater than zero.": "শূন্যের বেশি টাকা লিখুন।", "Use Opening stock for goods. This account is kept by the system.": "মালের জন্য প্রারম্ভিক মজুদ ব্যবহার করুন।",
    "{} already has an opening balance. Edit that one.": "{} এর প্রারম্ভিক হিসাব আগেই আছে। সেটি পরিবর্তন করুন।", "{}: opening stock needs a rate, or its cost will be wrong.": "{}: প্রারম্ভিক মজুদের দর লিখুন।", "Add at least one product.": "অন্তত একটি পণ্য দিন।",
    "Choose the party for a credit memo.": "বাকির মেমোর জন্য নাম বাছাই করুন।", "Cash paid cannot be more than the memo total. Enter extra money in Cash.": "মেমোর মোটের বেশি টাকা দেওয়া যাবে না। বাড়তি টাকা নগদ পাতায় লিখুন।", "Check discount, vehicle rent and load/unload.": "ছাড়, গাড়ি ভাড়া ও লোড/আনলোড দেখুন।",
    "A cash purchase needs a rate on every line.": "নগদ ক্রয়ে প্রতিটি মালের দর লাগবে।", "{}: discount is bigger than its price.": "{}: ছাড় দামের চেয়ে বেশি।", "Dryer no. {} was already entered (production no. {}).": "ড্রায়ার নং {} আগেই এন্ট্রি হয়েছে (উৎপাদন নং {})।",
    "Enter the dryer number.": "ড্রায়ার নম্বর লিখুন।", "Ratio %": "শতাংশ %", "Enter the rate for {}.": "{} এর দর লিখুন।", "Output amount {} must be bigger than input amount {}.": "উৎপাদনের টাকা {} ইনপুট টাকা {} এর চেয়ে বেশি হতে হবে।", "Output is {} kg but input is only {} kg. Check the bags.": "পেয়েছেন {} কেজি, কিন্তু ধান মাত্র {} কেজি। বস্তা দেখুন।", "By-product value is more than the total cost. Check the by-product rates.": "উপজাতের মূল্য মোট খরচের বেশি। উপজাতের দর দেখুন।",
    "Output value differs from cost by {} ({}%). The limit is {}%. Check the rates.": "মালের মূল্য আর খরচের পার্থক্য {} ({}%)। সীমা {}%। দর দেখুন।", "Choose two different accounts.": "দুটি আলাদা হিসাব বাছাই করুন।", "From and To godown are the same.": "দুই গুদাম একই। অন্য গুদাম বাছাই করুন।",
    "This purchase is not waiting for a rate.": "এই ক্রয়ের দর বাকি নেই।", "{}: enter the rate.": "{}: দর লিখুন।", "This entry is already cancelled.": "এই এন্ট্রি আগেই বাতিল হয়েছে।", "The rate of this purchase was fixed later. Cancel the rate fixing first.": "এই ক্রয়ের দর পরে বসানো হয়েছে। আগে দর বসানো বাতিল করুন।",
    "This day is closed. A manager can cancel the entry; then enter it again.": "এই দিন শেষ হয়ে গেছে। ম্যানেজার এন্ট্রি বাতিল করলে আবার লিখুন।", "Another user changed this entry. Open it again to see the new values.": "অন্য কেউ এই এন্ট্রি পরিবর্তন করেছেন। আবার খুলুন।", "Write why this entry is cancelled.": "কেন বাতিল করছেন লিখুন।",
    "This day is closed. Only a manager can cancel it.": "এই দিন শেষ হয়ে গেছে। শুধু ম্যানেজার বাতিল করতে পারবেন।", "The new date must be after the current business date.": "নতুন তারিখ বর্তমান কাজের দিনের পরে হতে হবে।", "Another user already closed this day.": "অন্য কেউ আগেই এই দিন শেষ করেছেন।",
    "Line {}: choose the product.": "লাইন {}: পণ্য বাছাই করুন।", "Line {}: choose the godown.": "লাইন {}: গুদাম বাছাই করুন।", "Choose the {}.": "নাম বাছাই করুন।", "{} is not a number.": "{}: সংখ্যা লিখুন।", "{} is too large.": "{}: সংখ্যাটি অনেক বড়।",
    "Write the name.": "নাম লিখুন।", "This name already exists.": "এই নাম আগেই আছে।", "This account is kept by the system.": "এই হিসাব সিস্টেম নিজে রাখে।", "The account type cannot change after entries are made.": "এন্ট্রি দেওয়ার পর হিসাবের ধরন বদলানো যাবে না।",
    "Some value in the form is not correct.": "ফর্মের কোনো তথ্য ঠিক নেই।", "Check the mon weight and the difference limit.": "মণের কেজি ও পার্থক্যের সীমা দেখুন।", "1 mon cannot change after goods are entered, because old rates would change.": "মাল এন্ট্রির পর মণের কেজি বদলানো যাবে না।",
}
JS = ("Enter the dryer number.", "Enter the rate.", "Choose the warehouse.", "Add Input", "Add Output", "Enter Bag Size.", "Enter Bag Qty to use Bag Rate.", "bag", "Not enough stock. Available:", "Enter Mon Qty to use Mon Rate.", "Choose the account.", "No cash name yet.", "No supplier or customer account yet.", "Today receive", "Today payment", "Name", "Save", "Cancel", "New account", "New cash name", "Contact no.", "Address", "No account selected.", "No name selected.", "Current balance", "Update Product", "Add Product", "Clear", "Press Update Product or Cancel first.", "Choose the godown.", "Remove", "Total", "No product added yet.", "Choose the product.", "Enter the quantity.", "Press Add Product first, or Clear it.", "Stay here", "Leave page", "Leave this page?", "This entry is not saved. If you leave, it will be lost.", "Saving", "Loading", "Load more", "No due", "due to us", "we owe", "After this memo", "Nothing found.", "Add new", "Auto", "After saving", "From stock",
      "Try again", "kg", "mon", "Cash memo: full payment", "No connection. Your entry is still on the screen; press Save again.",
      "Your session ended or your role does not allow this.", "The server could not save this. Press Save again.",
      "Save anyway and keep the difference as production profit or loss?",
      "Account name", "Proprietor", "Type", "Address", "Account No")
BN.update({"Previous balance": "আগের ব্যালেন্স", "Today receive": "আজকের জমা", "Today payment": "আজকের পেমেন্ট"})

BN.update({"Bag type": "বস্তার ধরন"})

_PATTERNS = [(re.compile("^" + re.escape(k).replace(r"\{\}", "(.+?)") + "$"), v) for k, v in BN.items() if "{}" in k]


def bangla():
    return (get_language() or "").startswith("bn")


BN.update({
    'Account Name': 'অ্যাকাউন্টের নাম',
    'Account Statement / Ledger': 'অ্যাকাউন্ট স্টেটমেন্ট / লেজার',
    'Accountant': 'হিসাবরক্ষক',
    'All': 'সব',
    'All reports': 'সব রিপোর্ট',
    'Asset': 'সম্পদ',
    'Asset Head': 'সম্পদের খাত',
    'Authorised Person': 'অনুমোদিত ব্যক্তি',
    'Bag Ledger': 'বস্তা লেজার',
    'Balance Sheet': 'ব্যালেন্স শিট',
    'Cash Book / Journal': 'ক্যাশ বই / জার্নাল',
    'Cash Scroll': 'ক্যাশ স্ক্রল',
    'Category/Item': 'ক্যাটাগরি/আইটেম',
    'Choose a product and press Show.': "পণ্য বেছে 'দেখুন' চাপুন।",
    'Choose an account and press Show.': "অ্যাকাউন্ট বেছে 'দেখুন' চাপুন।",
    'Closing Balance': 'সমাপনী ব্যালেন্স',
    'Closing Stock': 'সমাপনী মজুদ',
    'Closing stock': 'সমাপনী মজুদ',
    'Current Balance': 'বর্তমান ব্যালেন্স',
    'Customer & Supplier': 'ক্রেতা ও সরবরাহকারী',
    'Debtors / Creditors Balance': 'দেনাদার / পাওনাদার ব্যালেন্স',
    'Delete History': 'মুছে ফেলার ইতিহাস',
    'Deleted At': 'মোছার সময়',
    'Deleted By': 'যিনি মুছেছেন',
    'Dryer No': 'ড্রায়ার নং',
    'Final Account': 'চূড়ান্ত হিসাব',
    'GM/ Manager': 'জিএম / ম্যানেজার',
    'Godown wise Stock': 'গুদাম অনুযায়ী মজুদ',
    'Grand Total': 'সর্বমোট',
    'Head': 'খাত',
    'Input Amount': 'ইনপুট টাকা',
    'Input Kg': 'ইনপুট কেজি',
    'Interest': 'সুদ',
    'Interest % / month': 'মাসিক সুদ %',
    'Interest Calculation': 'সুদ হিসাব',
    'Interest Rate': 'সুদের হার',
    'Inventory Details': 'মালামালের বিস্তারিত',
    'Inventory Reports': 'মালামাল রিপোর্ট',
    'Item Name': 'আইটেমের নাম',
    'Journal': 'জার্নাল',
    'Last Tran Dt.': 'শেষ লেনদেন',
    'Liability': 'দায়',
    'Liability Head': 'দায়ের খাত',
    'Management Reports': 'ম্যানেজমেন্ট রিপোর্ট',
    'Manual No': 'ম্যানুয়াল নং',
    'Memo No': 'মেমো নং',
    'Net sales': 'নিট বিক্রয়',
    'Opening Balance': 'প্রারম্ভিক ব্যালেন্স',
    'Other': 'অন্যান্য',
    'Output Amount': 'আউটপুট টাকা',
    'Output Kg': 'আউটপুট কেজি',
    'Output by product': 'পণ্য অনুযায়ী আউটপুট',
    'Porta Rate': 'পড়তা দর',
    'Porta Value': 'পড়তা মূল্য',
    'Previous Balance': 'পূর্বের ব্যালেন্স',
    'Previous Stock': 'পূর্বের মজুদ',
    'Price': 'মূল্য',
    'Print Date': 'প্রিন্টের তারিখ',
    'Print Time': 'প্রিন্টের সময়',
    'Printed by': 'প্রিন্ট করেছেন',
    'Product Ledger': 'পণ্য লেজার',
    'Product Profit': 'পণ্যভিত্তিক লাভ',
    'Production In': 'উৎপাদন থেকে এসেছে',
    'Production No': 'উৎপাদন নং',
    'Production Summary': 'উৎপাদন সারাংশ',
    'Production Used': 'উৎপাদনে খরচ',
    'Production profit / loss': 'উৎপাদন লাভ / ক্ষতি',
    'Profit / Loss': 'লাভ / ক্ষতি',
    'Profit/Loss': 'লাভ/ক্ষতি',
    'Purchase / Sales': 'ক্রয় / বিক্রয়',
    'Purchase Ledger': 'ক্রয় লেজার',
    'Purchase Return': 'ক্রয় ফেরত',
    'Quantity': 'পরিমাণ',
    'Report': 'রিপোর্ট',
    'Sale Return': 'বিক্রয় ফেরত',
    'Stock Report': 'মজুদ রিপোর্ট',
    'Stock Report (Item)': 'মজুদ রিপোর্ট (আইটেম)',
    'Stock Report Details': 'মজুদ রিপোর্ট বিস্তারিত',
    'Sub Head': 'সাব হেড',
    'Subtotal': 'উপ-মোট',
    'Summary': 'সারাংশ',
    'Total Qty': 'মোট পরিমাণ',
    'Total expense': 'মোট খরচ',
    'Transaction Reports': 'লেনদেন রিপোর্ট',
    'Transport and loading': 'পরিবহন ও লোডিং',
    'User Name': 'ব্যবহারকারী',
    'Vehicle No': 'গাড়ি নং',
    'Account No': 'অ্যাকাউন্ট নং',
    'Description': 'বিবরণ',
    'Debit': 'ডেবিট',
    'Bag Rate': 'বস্তার দর',
    'Receive': 'প্রাপ্তি',
    'Payment': 'প্রদান',
    'Profit': 'লাভ',
    'Loss': 'ক্ষতি',
    'month': 'মাস',
})


BN.update({"Select account": "অ্যাকাউন্ট বেছে নিন", "Select product": "পণ্য বেছে নিন"})


BN.update({k: v for k, v in {"Account name": "অ্যাকাউন্টের নাম", "Proprietor": "মালিক", "Type": "ধরন", "Address": "ঠিকানা",
                           "Account No": "অ্যাকাউন্ট নং"}.items() if k not in BN})


def tr(text):
    return BN.get(str(text), text) if bangla() and text else text


def tr_message(error):
    """Bangla for a message that has names or numbers in it."""
    text = str(error)
    if not bangla():
        return text
    if text in BN:
        return BN[text]
    for pattern, words in _PATTERNS:
        found = pattern.match(text)
        if found:
            return words.format(*found.groups()) if words.count("{}") else words
    return text


BN.update({
    "Transaction": "লেনদেন", "Sales": "বিক্রয়", "Production Form": "উৎপাদন ফর্ম", "Cash Transaction": "নগদ লেনদেন",
    "Post Purchase Rate Fixing": "ক্রয়ের দর বসানো", "Mill reports": "মিল রিপোর্ট", "Banks": "ব্যাংক", "Mill setup": "মিল সেটআপ",
    "Settings": "সেটিংস", "Bank name": "ব্যাংকের নাম", "Branch name": "শাখার নাম", "Contact": "যোগাযোগ", "Enabled": "চালু",
    "Add bank": "ব্যাংক যোগ করুন", "Change bank": "ব্যাংক পরিবর্তন", "Delete": "মুছুন", "Delete this bank?": "এই ব্যাংক মুছবেন?",
    "No bank yet": "এখনো কোনো ব্যাংক নেই", "Bank saved.": "ব্যাংক সেভ হয়েছে।", "Bank deleted.": "ব্যাংক মুছে ফেলা হয়েছে।",
    "This bank branch already exists.": "এই ব্যাংক শাখা আগে থেকেই আছে।", "Cancel": "বাতিল", "Edit": "পরিবর্তন",
    "Daily": "দৈনিক", "Weekly": "সাপ্তাহিক", "Monthly": "মাসিক", "One date": "একটি তারিখ", "Date range": "তারিখ থেকে তারিখ",
    "Many dates": "একাধিক তারিখ", "Period": "সময়", "Mode": "ধরন", "Bag/Ctn Qty": "বস্তা/কার্টন সংখ্যা", "Mon Qty": "মণ পরিমাণ", "Unit Qty": "একক পরিমাণ", "Bag/Ctn Rate": "বস্তা/কার্টন দর", "Mon Rate": "মণ দর", "Unit Rate": "একক দর", "Warehouse": "গুদাম", "Select warehouse": "গুদাম বাছাই করুন", "Choose the warehouse.": "গুদাম বাছাই করুন।", "From account": "যে হিসাব থেকে", "To account": "যে হিসাবে", "Received into": "কোথায় জমা হলো", "Paid from": "কোথা থেকে দেওয়া হলো", "Bank or other account": "ব্যাংক বা অন্য হিসাব", "Account details": "হিসাবের বিবরণ", "After this entry": "এই এন্ট্রির পরে", "Balance now": "বর্তমান ব্যালেন্স", "Account": "হিসাব", "Choose the account.": "হিসাব বেছে নিন।", "Yearly": "বার্ষিক", "dates": "টি তারিখ", "Show": "দেখুন", "Add date": "তারিখ যোগ", "From": "থেকে", "To": "পর্যন্ত",
    "Total Sales": "মোট বিক্রয়", "Cash Sales": "নগদ বিক্রয়", "Credit Sales": "বাকি বিক্রয়", "Total Purchase": "মোট ক্রয়",
    "Cash Purchase": "নগদ ক্রয়", "Credit Purchase": "বাকি ক্রয়", "Cash Received": "নগদ আদায়", "Cash Paid": "নগদ পরিশোধ",
    "Cash In Hand": "হাতে নগদ", "Sales and purchase": "বিক্রয় ও ক্রয়", "Cash received and paid": "নগদ আদায় ও পরিশোধ",
    "Show as table": "টেবিলে দেখুন", "Purchase": "ক্রয়", "at the end of": "দিন শেষে", "Stop": "বাদ",
})


for _key, _bn in {'Cash Transaction': 'নগদ লেনদেন', 'Transfer Transaction': 'ট্রান্সফার লেনদেন', 'Transaction Mode': 'লেনদেনের ধরন', 'Payment': 'পরিশোধ', 'Receive': 'আদায়', 'Account name': 'হিসাবের নাম', 'Account No': 'হিসাব নং', 'Contra A/c': 'বিপরীত হিসাব', 'Description': 'বিবরণ', 'Authorized by': 'অনুমোদনকারী', 'Authorized': 'অনুমোদিত', 'Credit': 'বাকি', 'Previous balance': 'আগের ব্যালেন্স', 'Current due': 'বর্তমান বাকি', 'Label print': 'লেবেল প্রিন্ট', 'Short memo': 'ছোট মেমো', 'Comment': 'মন্তব্য', 'Bag Rate': 'বস্তার দর', 'Piece/Kg Rate': 'পিস/কেজি দর', 'Category': 'ক্যাটাগরি', 'Sales Rate Information': 'বিক্রয় দর', 'Purchase Rate Information': 'ক্রয় দর', 'Cash Authorization': 'নগদ অনুমোদন', 'Inventory Authorization': 'মাল অনুমোদন', 'Authorize selected': 'বাছাই করা অনুমোদন দিন', 'Waiting': 'অপেক্ষায়', 'Nothing is waiting': 'অপেক্ষায় কিছু নেই', 'After authorization staff cannot change the entry.': 'অনুমোদনের পর কর্মচারী পরিবর্তন করতে পারবে না।', 'Select all': 'সব বাছাই', 'Current date': 'বর্তমান তারিখ', 'Next date': 'পরের তারিখ', 'Opening balance': 'প্রারম্ভিক ব্যালেন্স', 'Closing balance': 'সমাপনী ব্যালেন্স', 'Debit': 'ডেবিট', 'Counted': 'গোনা টাকা', 'Difference': 'পার্থক্য', 'Note / coin': 'নোট / কয়েন', 'Qty': 'সংখ্যা', 'Account statement': 'হিসাব বিবরণী', 'Final account': 'চূড়ান্ত হিসাব', 'Cash before': 'আগের নগদ', 'Product profit': 'পণ্যের লাভ', 'Cost': 'খরচ', 'Profit': 'লাভ', 'Loss': 'ক্ষতি', 'Serial wise production profit': 'সিরিয়াল অনুযায়ী উৎপাদন লাভ', 'Output value uses the Sales Rate of each product.': 'আউটপুটের মূল্য প্রতিটি পণ্যের বিক্রয় দরে ধরা হয়।', 'Input cost': 'ইনপুট খরচ', 'Output value': 'আউটপুট মূল্য', 'No sales rate': 'বিক্রয় দর নেই', 'Total output / total input': 'মোট আউটপুট / মোট ইনপুট', 'Purchase (Mon Rate)': 'ক্রয় (মণ দর)', 'Production Form (Multi Input)': 'উৎপাদন ফর্ম (একাধিক ইনপুট)', 'Godown Transfer': 'গুদাম ট্রান্সফার', 'This entry is authorized. Only an admin can change it.': 'এই এন্ট্রি অনুমোদিত। শুধু অ্যাডমিন পরিবর্তন করতে পারবে।'}.items():
    BN.setdefault(_key, _bn)


def translate_to(text, lang):
    return BN.get(text, text) if lang == "bn" else text


def js_words():
    return {k: BN[k] for k in JS} if bangla() else {}


NUMBERS = ("শূন্য এক দুই তিন চার পাঁচ ছয় সাত আট নয় দশ এগারো বারো তেরো চৌদ্দ পনেরো ষোলো সতেরো আঠারো উনিশ বিশ একুশ বাইশ তেইশ চব্বিশ পঁচিশ ছাব্বিশ সাতাশ আটাশ উনত্রিশ "
           "ত্রিশ একত্রিশ বত্রিশ তেত্রিশ চৌত্রিশ পঁয়ত্রিশ ছত্রিশ সাঁইত্রিশ আটত্রিশ উনচল্লিশ চল্লিশ একচল্লিশ বিয়াল্লিশ তেতাল্লিশ চুয়াল্লিশ পঁয়তাল্লিশ ছেচল্লিশ সাতচল্লিশ আটচল্লিশ উনপঞ্চাশ "
           "পঞ্চাশ একান্ন বায়ান্ন তিপ্পান্ন চুয়ান্ন পঞ্চান্ন ছাপ্পান্ন সাতান্ন আটান্ন উনষাট ষাট একষট্টি বাষট্টি তেষট্টি চৌষট্টি পঁয়ষট্টি ছেষট্টি সাতষট্টি আটষট্টি উনসত্তর "
           "সত্তর একাত্তর বাহাত্তর তিয়াত্তর চুয়াত্তর পঁচাত্তর ছিয়াত্তর সাতাত্তর আটাত্তর উনআশি আশি একাশি বিরাশি তিরাশি চুরাশি পঁচাশি ছিয়াশি সাতাশি অষ্টআশি উননব্বই "
           "নব্বই একানব্বই বিরানব্বই তিরানব্বই চুরানব্বই পঁচানব্বই ছিয়ানব্বই সাতানব্বই আটানব্বই নিরানব্বই").split()


def _spell(n):
    if n < 100:
        return NUMBERS[n]
    for size, name in ((10 ** 7, "কোটি"), (10 ** 5, "লাখ"), (1000, "হাজার"), (100, "শত")):
        if n >= size:
            return f"{_spell(n // size)} {name}" + (f" {_spell(n % size)}" if n % size else "")


def in_words_bn(value):
    value = abs(Decimal(value or 0))
    paisa = int((value % 1) * 100)
    return _spell(int(value)) + " টাকা" + (f" {_spell(paisa)} পয়সা" if paisa else "") + " মাত্র"


BN.update({
    "Output amount": "উৎপাদনের টাকা",
    "Input amount (paddy cost)": "ইনপুট টাকা (ধানের খরচ)",
    "Milling cost": "ভাঙানোর খরচ",
    "Production profit": "উৎপাদন লাভ",
    "Output amount must be bigger than input amount.": "উৎপাদনের টাকা ইনপুট টাকার চেয়ে বেশি হতে হবে।",
    "Enter the rate.": "দর লিখুন।",
})
