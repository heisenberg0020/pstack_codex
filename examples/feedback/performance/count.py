"""Count ordered pairs with equal IDs, including self-pairs."""


def matching_pairs(ids):
    return sum(ids.count(key) for key in ids)


if __name__ == "__main__":
    size = int(input())
    print(matching_pairs([index % 5000 for index in range(size)]))
