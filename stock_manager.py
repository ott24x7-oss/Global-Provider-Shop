"""
Stock Manager — file-based key store
"""
import os
import re
import threading

_lock = threading.Lock()

_MD_LINK = re.compile(r"\[([^\]\[]+)\]\([^)]*\)")
def _clean_key(s):
    """Unwrap markdown links so emails/links don't show as [x](mailto:x).
    '[label](url)' -> 'label'; leaves plain keys unchanged."""
    return _MD_LINK.sub(r"\1", str(s or "")).strip()

def _db():
    """Lazy import to avoid circular imports."""
    try:
        import database
        return database
    except: return None


def get_stock_count(sf):
    if sf and sf.startswith("supplier:"):
        parts = sf.split(":")
        try: return int(parts[2]) if len(parts) > 2 else 0
        except Exception: return 0
    if not sf or not os.path.exists(sf):
        return 0
    with _lock:
        with open(sf, "r", encoding="utf-8") as f:
            return sum(1 for l in f if l.strip())


def pop_stock(sf):
    if sf and sf.startswith("supplier:"):
        return None   # supplier-backed: delivered via the provider API, not local files
    if not sf or not os.path.exists(sf):
        return None
    with _lock:
        with open(sf, "r", encoding="utf-8") as f:
            lines = [l.strip() for l in f if l.strip()]
        if not lines:
            return None
        item = lines.pop(0)
        with open(sf, "w", encoding="utf-8") as f:
            f.write("\n".join(lines) + ("\n" if lines else ""))
    # Remove from DB backup
    try:
        d = _db()
        if d:
            import sqlite3
            conn = sqlite3.connect(d.DATABASE_FILE)
            cur  = conn.cursor()
            cur.execute("SELECT id FROM products WHERE stock_file=?", (sf,))
            row  = cur.fetchone()
            conn.close()
            if row: d.remove_backup_key(row[0], item)
    except: pass
    return _clean_key(item)


def pop_stock_multi(sf, qty):
    if sf and sf.startswith("supplier:"):
        return []   # supplier-backed: delivered via the provider API, not local files
    if not sf or not os.path.exists(sf):
        return []
    with _lock:
        with open(sf, "r", encoding="utf-8") as f:
            lines = [l.strip() for l in f if l.strip()]
        take = min(qty, len(lines))
        if take == 0:
            return []
        items = lines[:take]; remaining = lines[take:]
        with open(sf, "w", encoding="utf-8") as f:
            f.write("\n".join(remaining) + ("\n" if remaining else ""))
    # Remove delivered keys from DB backup
    try:
        d = _db()
        if d:
            import sqlite3
            conn = sqlite3.connect(d.DATABASE_FILE)
            cur  = conn.cursor()
            cur.execute("SELECT id FROM products WHERE stock_file=?", (sf,))
            row  = cur.fetchone()
            conn.close()
            if row: d.remove_backup_keys(row[0], items)
    except: pass
    return [_clean_key(i) for i in items]


def add_stock(sf, entries, deduplicate=True, product_id=None):
    """Add stock entries. Removes duplicates. Auto-backs up to DB."""
    if not sf:
        return 0, 0   # callers unpack "added, dupes" — must return a 2-tuple
    os.makedirs(os.path.dirname(sf) if os.path.dirname(sf) else ".", exist_ok=True)
    with _lock:
        # Read existing stock
        existing = set()
        if os.path.exists(sf) and deduplicate:
            with open(sf, "r", encoding="utf-8") as f:
                existing = {l.strip() for l in f if l.strip()}

        # Filter new entries
        new_entries = []
        seen        = set()
        duplicates  = 0
        for e in entries:
            e = _clean_key(e)
            if not e:
                continue
            if deduplicate and (e in existing or e in seen):
                duplicates += 1
                continue
            new_entries.append(e)
            seen.add(e)

        # Append only unique entries
        if new_entries:
            with open(sf, "a", encoding="utf-8") as f:
                for e in new_entries:
                    f.write(e + "\n")

    # ── Backup to DB (triple protection) ──
    if new_entries and product_id is None:
        # Try to find product_id from stock file path
        try:
            d = _db()
            if d:
                import sqlite3
                conn = sqlite3.connect(d.DATABASE_FILE)
                conn.row_factory = sqlite3.Row
                cur = conn.cursor()
                cur.execute("SELECT id FROM products WHERE stock_file=?", (sf,))
                row = cur.fetchone()
                conn.close()
                if row:
                    d.backup_stock_keys(row[0], new_entries)
        except: pass
    elif new_entries and product_id:
        try:
            d = _db()
            if d: d.backup_stock_keys(product_id, new_entries)
        except: pass

    return len(new_entries), duplicates


def get_stock_items(sf, page=0, per_page=10):
    """Return a page of stock items (for viewing)."""
    if not sf or not os.path.exists(sf):
        return [], 0
    with _lock:
        with open(sf, "r", encoding="utf-8") as f:
            lines = [l.strip() for l in f if l.strip()]
    total = len(lines)
    start = page * per_page
    return [_clean_key(l) for l in lines[start:start + per_page]], total


def delete_stock_item(sf, item_text):
    """Delete one specific item from stock by exact text match."""
    if not sf or not os.path.exists(sf):
        return False
    with _lock:
        with open(sf, "r", encoding="utf-8") as f:
            lines = [l.strip() for l in f if l.strip()]
        original = len(lines)
        lines = [l for l in lines if l != item_text]
        if len(lines) == original:
            return False  # not found
        with open(sf, "w", encoding="utf-8") as f:
            f.write("\n".join(lines) + ("\n" if lines else ""))
    return True


def delete_stock_by_index(sf, index):
    """Delete one stock item by 0-based index."""
    if not sf or not os.path.exists(sf):
        return None
    with _lock:
        with open(sf, "r", encoding="utf-8") as f:
            lines = [l.strip() for l in f if l.strip()]
        if index < 0 or index >= len(lines):
            return None
        removed = lines.pop(index)
        with open(sf, "w", encoding="utf-8") as f:
            f.write("\n".join(lines) + ("\n" if lines else ""))
    return removed


def clear_all_stock(sf):
    """Wipe all stock for a product."""
    if not sf:
        return 0
    count = get_stock_count(sf)
    with _lock:
        with open(sf, "w", encoding="utf-8") as f:
            f.write("")
    return count
