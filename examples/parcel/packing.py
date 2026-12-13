def price(items):
    units = int(items) if items.isdecimal() else 0
    return ((units + 5) // 6) * 4
