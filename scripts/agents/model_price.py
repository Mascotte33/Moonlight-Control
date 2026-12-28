PER_MILLION = {
    "claude-opus-5-6": {"input": 4.0, "output": 20.0, "cache_write": 8.0, "cache_read": 0.2},
    "claude-opus-5-5": {"input": 4.0, "output": 20.0, "cache_write": 8.0, "cache_read": 0.2},
    "claude-sonnet-5-6": {"input": 2.0, "output": 10.0, "cache_write": 4.0, "cache_read": 0.1},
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
