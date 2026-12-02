PER_MILLION = {
    "claude-opus-5-5": {"input": 5.0, "output": 25.0, "cache_write": 6.25, "cache_read": 0.5},
    "claude-sonnet-5-5": {"input": 2.0, "output": 10.0, "cache_write": 4.0, "cache_read": 0.1},
}


def price_for(model):
    for name, price in PER_MILLION.items():
        if model and model.startswith(name):
            return price
    return None


def cost_usd(model, split):
    price = price_for(model)
    if price is None:
        return None
    total = sum(split[key] * price[key] for key in price) / 1_000_000
    return round(total, 4)
