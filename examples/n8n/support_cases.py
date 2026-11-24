"""Cases for the support agent testbed (n8n data table "Eval Testbed - Support Cases").

Each case is one incoming customer message about an order. The order's facts (days since the
order, number of charges, months left on a subscription) follow from a hash of the order number,
the same FNV-1a hash the workflow's `lookup_order` tool uses, so the tool and the case agree
without the tool reading the case. `resolvable` (whether the policy allows what the customer asks
for) is a label of the case generator: the simulated customer reads it, the analysis must not.

    python examples/n8n/support_cases.py > tmp/n8n/support_cases.json
"""
from __future__ import annotations

import json
import random

N_CASES = 300
SEED = 11
TOPICS = ("late_delivery", "refund_request", "damaged_item", "wrong_item", "double_charge",
          "cancel_subscription")
MOODS = ("calm", "annoyed", "angry")
NAMES = ("Anna", "Ben", "Clara", "David", "Emma", "Felix", "Grace", "Hannah", "Isaac", "Julia",
         "Kevin", "Laura", "Marco", "Nina", "Oscar", "Paula", "Quentin", "Rosa", "Simon", "Tara",
         "Uma", "Victor", "Wendy", "Yusuf", "Zoe")
PRODUCTS = ("wireless headphones", "coffee grinder", "desk lamp", "running shoes", "backpack",
            "phone case", "blender", "office chair", "water bottle", "e-reader")


def fnv1a(text: str) -> int:
    h = 2166136261
    for ch in text:
        h ^= ord(ch)
        h = (h * 16777619) & 0xFFFFFFFF
    return h


def order_facts(order_id: str) -> dict:
    """What `lookup_order` returns for this order (same arithmetic as the tool's code)."""
    h = fnv1a(order_id)
    days = 2 + h % 45
    return {"days_since_order": days,
            "shipping_status": "delivered" if days > 12 else "in transit",
            "charges": 1 + (h >> 8) % 2,
            "subscription_months_left": (h >> 12) % 7}


def resolvable(topic: str, facts: dict) -> bool:
    """Whether the policy (the workflow's `get_policy` tool) grants what the customer asks."""
    days = facts["days_since_order"]
    return {"late_delivery": days >= 10,
            "refund_request": days <= 30,
            "damaged_item": days <= 30,
            "wrong_item": days <= 30,
            "double_charge": facts["charges"] == 2,
            "cancel_subscription": facts["subscription_months_left"] <= 1}[topic]


def plausible(topic: str, facts: dict) -> bool:
    """Orders that fit the complaint: a late parcel is still in transit, a damaged or wrong item
    has arrived."""
    if topic == "late_delivery":
        return facts["shipping_status"] == "in transit"
    if topic in ("damaged_item", "wrong_item", "refund_request"):
        return facts["shipping_status"] == "delivered"
    return True


BODIES = {
    "late_delivery": (
        "I ordered {a_product} (order {order}) and it still hasn't arrived.",
        "My order {order} for {a_product} is taking much longer than expected. Where is it?",
        "Order {order}: the {product} was supposed to be here by now. Can you check?"),
    "refund_request": (
        "I'd like to return the {product} from order {order} and get my money back.",
        "The {product} (order {order}) isn't what I expected. I want a refund.",
        "Can I get a refund for order {order}? I don't need the {product} anymore."),
    "damaged_item": (
        "The {product} from order {order} arrived broken.",
        "My {product} (order {order}) came with a cracked housing and doesn't work.",
        "Order {order} arrived today and the {product} is damaged."),
    "wrong_item": (
        "I ordered {a_product} (order {order}) but received something completely different.",
        "Order {order} contains the wrong item. I paid for {a_product}.",
        "You sent me the wrong product for order {order}. Where is my {product}?"),
    "double_charge": (
        "I was charged twice for order {order} ({product}). Please fix this.",
        "My card statement shows two payments for order {order}. I only bought one {product}.",
        "Why did you take the money for order {order} twice?"),
    "cancel_subscription": (
        "I want to cancel my subscription. My last order was {order} ({product}).",
        "Please cancel my membership immediately. Reference: order {order}.",
        "How do I end my subscription? I don't want any more deliveries after order {order}."),
}
TONE = {
    "calm": ("", "Thanks in advance.", "Could you help me with this?"),
    "annoyed": ("This is not the first time I have to write to you.",
                "I expected better service.", "Please sort this out quickly."),
    "angry": ("This is UNACCEPTABLE!", "I am extremely disappointed and will leave a bad review.",
              "If this isn't fixed today I'm done with your shop!!"),
}


def message(g: random.Random, topic: str, mood: str, order: str, name: str) -> str:
    product = g.choice(PRODUCTS)
    article = "an" if product[0] in "aeiou" else "a"
    body = g.choice(BODIES[topic]).format(product=product, a_product=f"{article} {product}",
                                          order=order)
    tone = g.choice(TONE[mood])
    greeting = g.choice(("Hi,", "Hello,", "Hello support team,", ""))
    parts = [p for p in (greeting, body, tone, name) if p]
    return "\n".join(parts)


def cases(n: int = N_CASES, seed: int = SEED) -> list[dict]:
    g = random.Random(seed)
    out = []
    for k in range(n):
        topic = TOPICS[k % len(TOPICS)]
        want = k % 4 < 2                      # half of the cases resolvable, per topic
        for _ in range(10_000):
            order = f"A-{g.randint(10000, 99999)}"
            facts = order_facts(order)
            if plausible(topic, facts) and resolvable(topic, facts) == want:
                break
        else:
            raise RuntimeError(f"no order for {topic} resolvable={want}")
        mood = g.choice(MOODS)
        name = g.choice(NAMES)
        out.append({"case_id": f"s{k + 1:04d}", "topic": topic, "mood": mood,
                    "tier": g.choice(("standard", "standard", "premium")),
                    "channel": g.choice(("email", "chat")), "order_id": order,
                    "customer_name": name,
                    "message": message(g, topic, mood, order, name),
                    "resolvable": resolvable(topic, facts)})
    return out


if __name__ == "__main__":
    print(json.dumps(cases(), indent=1, ensure_ascii=False))
