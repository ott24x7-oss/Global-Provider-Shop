"""
Run this once to seed payment methods from the HTML design into the database.
python3 seed_payments.py
"""
import sys; sys.path.insert(0,'.')
import database as db, sqlite3

db.init_db()

conn = sqlite3.connect('data/shop.db')
conn.row_factory = sqlite3.Row

# Clear existing payment methods and re-seed cleanly
existing = conn.execute("SELECT COUNT(*) FROM payment_methods").fetchone()[0]
print(f"Existing payment methods: {existing}")

# Insert all methods from your HTML design
methods = [
    # (method_type, display_name, value, extra_note, sort_order)
    # ⚠️ PLACEHOLDERS — replace every value with YOUR OWN Global Provider Shop accounts
    #    before running, or just add payment methods from the /admin panel instead.
    ("upi_id",     "UPI — Global Provider Shop",          "YOUR_UPI_ID@bank",                             "GPay, PhonePe, Paytm, BHIM, CRED all work. INR only.", 1),
    ("upi_id",     "UPI — Global Provider Shop Business", "YOUR_BUSINESS_UPI@bank",                        "Business UPI. GPay, PhonePe, Paytm all work.", 2),
    ("binance",    "Binance Pay ID",              "YOUR_BINANCE_PAY_ID",                          "Use Binance app → Pay → Enter Pay ID. Any crypto.", 3),
    ("usdt_bep20", "USDT BEP20 (BSC)",           "YOUR_USDT_BEP20_ADDRESS",                      "IMPORTANT: Send ONLY on BNB Smart Chain (BEP20). Other networks = lost funds.", 4),
    ("ltc",        "Litecoin (LTC)",              "YOUR_LTC_ADDRESS",                             "Send only on Litecoin network.", 5),
    ("paypal",     "PayPal",                      "https://www.paypal.me/YOUR_PAYPAL",            "USD payment. PayPal adds ~7% fee. Send as Friends & Family to avoid fees.", 6),
]

for m in methods:
    # Check if already exists by value
    exists = conn.execute("SELECT id FROM payment_methods WHERE value=?", (m[2],)).fetchone()
    if exists:
        print(f"  Already exists: {m[1]}")
        continue
    conn.execute(
        "INSERT INTO payment_methods(method_type,display_name,value,extra_note,sort_order,active) VALUES(?,?,?,?,?,1)",
        m
    )
    print(f"  ✅ Added: {m[1]}")

conn.commit()
conn.close()
db._pm_cache.clear()
print("\nDone! All payment methods seeded.")
