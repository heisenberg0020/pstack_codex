from packing import price

assert [price(q) for q in ("0", "1", "6", "7", "13", "oops")] == [0, 4, 4, 8, 12, 0]
