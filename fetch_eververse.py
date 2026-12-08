import json
import os
from datetime import datetime, timezone
from pathlib import Path
import requests

API_ROOT = "https://www.bungie.net/Platform"
BUNGIE_WEB = "https://www.bungie.net"
EVERVERSE_HASH = "3361454721"

CURRENCIES = {
    2817410917: "Bright Dust",
    3147280338: "Silver",
}
CLASS_NAMES = {0: "Titan", 1: "Hunter", 2: "Warlock", 3: "All Classes"}

GROUP_ORDER = [
    "Shaders",
    "Armor & Ornaments",
    "Weapon Ornaments",
    "Emotes",
    "Ghosts, Ships & Vehicles",
    "Finishers & Flair",
    "Bundles & Sets",
    "Other",
]

SINGULAR_LABELS = {
    "Shaders": "Shader",
    "Armor & Ornaments": "Armor & Ornament",
    "Weapon Ornaments": "Weapon Ornament",
    "Emotes": "Emote",
    "Ghosts, Ships & Vehicles": "Ghost / Ship / Vehicle",
    "Finishers & Flair": "Finisher / Flair",
    "Bundles & Sets": "Bundle / Set",
    "Other": "Other Item",
}

CACHE_FILE = Path("manifest_cache.json")
OUTPUT_FILE = Path("docs/eververse.json")


def get_item_group(item):
    item_type = (item.get("itemType") or "").lower()
    name = (item.get("name") or "").lower()

    if "shader" in item_type:
        return "Shaders"
    if "weapon ornament" in item_type:
        return "Weapon Ornaments"
    if any(
        k in item_type
        for k in (
            "helmet",
            "gauntlet",
            "chest",
            "leg",
            "class item",
            "mark",
            "cloak",
            "bond",
            "universal ornament",
            "armor",
        )
    ):
        return "Armor & Ornaments"
    if "emote" in item_type:
        return "Emotes"
    if any(k in item_type for k in ("finisher", "transmat", "projection")):
        return "Finishers & Flair"
    if any(
        k in item_type
        for k in ("ghost", "ship", "vehicle", "sparrow", "skimmer")
    ):
        return "Ghosts, Ships & Vehicles"
    if (
        "bundle" in item_type
        or "package" in item_type
        or "bundle" in name
        or "set" in name
    ):
        return "Bundles & Sets"
    return "Other"


def load_cache():
    if CACHE_FILE.exists():
        return json.loads(CACHE_FILE.read_text(encoding="utf-8"))
    return {"items": {}, "vendor": {}}


def save_cache(cache):
    CACHE_FILE.write_text(json.dumps(cache, indent=2), encoding="utf-8")


def refresh_bungie_tokens():
    resp = requests.post(
        f"{API_ROOT}/App/OAuth/token/",
        data={
            "grant_type": "refresh_token",
            "refresh_token": os.environ["BUNGIE_REFRESH_TOKEN"],
            "client_id": os.environ["BUNGIE_CLIENT_ID"],
            "client_secret": os.environ["BUNGIE_CLIENT_SECRET"],
        },
        timeout=25,
    )
    resp.raise_for_status()
    return resp.json()


def get_manifest_entity(entity_type, entity_hash, headers, cache):
    bucket = "vendor" if entity_type == "DestinyVendorDefinition" else "items"
    key = str(entity_hash)
    if key in cache[bucket]:
        cached = cache[bucket][key]
        if bucket != "vendor" or "name" in cached:
            return cached

    resp = requests.get(
        f"{API_ROOT}/Destiny2/Manifest/{entity_type}/{key}/",
        headers=headers,
        timeout=20,
    )
    if resp.status_code != 200:
        return {}

    payload = resp.json()
    if payload.get("ErrorCode") != 1:
        return {}

    raw = payload["Response"]
    display = raw.get("displayProperties", {})
    if bucket == "vendor":
        cleaned = {
            "name": display.get("name", ""),
            "subtitle": display.get("subtitle", ""),
            "failureStrings": raw.get("failureStrings", []),
            "displayCategories": [
                c.get("displayProperties", {}).get("name", "Store")
                for c in raw.get("displayCategories", [])
            ],
        }
    else:
        icon = display.get("icon", "")
        cleaned = {
            "name": display.get("name") or "Classified Item",
            "description": display.get("description", ""),
            "icon": f"{BUNGIE_WEB}{icon}" if icon.startswith("/") else icon,
            "itemType": raw.get("itemTypeDisplayName") or "Eververse Item",
            "classType": CLASS_NAMES.get(raw.get("classType", 3), "All Classes"),
        }

    cache[bucket][key] = cleaned
    return cleaned


def fetch_profile_currencies(membership_type, membership_id, headers, cache):
    """Fetch account Bright Dust and Silver balances via ProfileCurrencies (103)."""
    balances = {"Bright Dust": 0, "Silver": 0}
    icons = {}

    for curr_hash, curr_name in CURRENCIES.items():
        curr_def = get_manifest_entity(
            "DestinyInventoryItemDefinition", curr_hash, headers, cache
        )
        icons[curr_name] = curr_def.get("icon", "")

    resp = requests.get(
        f"{API_ROOT}/Destiny2/{membership_type}/Profile/{membership_id}/",
        headers=headers,
        params={"components": "103"},
        timeout=20,
    )
    if resp.status_code == 200:
        payload = resp.json()
        if payload.get("ErrorCode") == 1:
            items = (
                payload.get("Response", {})
                .get("profileCurrencies", {})
                .get("data", {})
                .get("items", [])
            )
            for entry in items:
                curr_name = CURRENCIES.get(entry.get("itemHash"))
                if curr_name:
                    balances[curr_name] = entry.get("quantity", 0)

    return balances, icons


def main():
    tokens = refresh_bungie_tokens()
    access_token = tokens["access_token"]
    new_refresh_token = tokens.get("refresh_token", "")

    github_env = os.environ.get("GITHUB_ENV")
    if github_env and new_refresh_token:
        with open(github_env, "a", encoding="utf-8") as env_file:
            env_file.write(f"NEW_REFRESH_TOKEN={new_refresh_token}\n")

    headers = {
        "X-API-Key": os.environ["BUNGIE_API_KEY"],
        "Authorization": f"Bearer {access_token}",
    }

    cache = load_cache()
    membership_type = os.environ["DESTINY_MEMBERSHIP_TYPE"]
    membership_id = os.environ["DESTINY_MEMBERSHIP_ID"]
    character_ids = [
        c.strip() for c in os.environ["DESTINY_CHARACTER_IDS"].split(",") if c.strip()
    ]

    currency_balances, currency_icons = fetch_profile_currencies(
        membership_type, membership_id, headers, cache
    )

    merged_items = {}

    for char_id in character_ids:
        url = (
            f"{API_ROOT}/Destiny2/{membership_type}/Profile/{membership_id}"
            f"/Character/{char_id}/Vendors/"
        )
        resp = requests.get(
            url, headers=headers, params={"components": "400,401,402"}, timeout=25
        )
        resp.raise_for_status()
        data = resp.json()["Response"]

        vendors_map = data.get("vendors", {}).get("data", {})
        categories_map = data.get("categories", {}).get("data", {})
        sales_map = data.get("sales", {}).get("data", {})

        for vendor_hash in vendors_map.keys():
            vendor_sales_obj = sales_map.get(vendor_hash, {})
            sales = (
                vendor_sales_obj.get("saleItems")
                or vendor_sales_obj.get("sales")
                or {}
            )
            if not sales:
                continue

            vendor_def = get_manifest_entity(
                "DestinyVendorDefinition", vendor_hash, headers, cache
            )
            vendor_name = vendor_def.get("name") or ""
            vendor_subtitle = vendor_def.get("subtitle") or ""

            has_eververse_currency = any(
                c.get("itemHash") in CURRENCIES
                for sale in sales.values()
                for c in sale.get("costs", [])
            )
            is_eververse = (
                str(vendor_hash) == EVERVERSE_HASH
                or "eververse" in f"{vendor_name} {vendor_subtitle}".lower()
                or has_eververse_currency
            )
            if not is_eververse:
                continue

            failure_strings = vendor_def.get("failureStrings", [])
            display_categories = vendor_def.get("displayCategories", [])

            sale_to_category = {}
            categories = categories_map.get(vendor_hash, {}).get("categories", [])
            for cat in categories:
                cat_idx = cat.get("displayCategoryIndex", 0)
                cat_name = (
                    display_categories[cat_idx]
                    if 0 <= cat_idx < len(display_categories) and display_categories[cat_idx]
                    else (vendor_name or vendor_subtitle or "Featured")
                )
                for item_idx in cat.get("itemIndexes", []):
                    sale_to_category[str(item_idx)] = cat_name

            for sale_idx, sale in sales.items():
                item_hash = sale["itemHash"]
                item_info = get_manifest_entity(
                    "DestinyInventoryItemDefinition", item_hash, headers, cache
                )

                costs = sale.get("costs", [])
                if costs:
                    cost_hash = costs[0]["itemHash"]
                    cost_qty = costs[0]["quantity"]
                    currency = CURRENCIES.get(cost_hash)
                    if not currency:
                        curr_def = get_manifest_entity(
                            "DestinyInventoryItemDefinition", cost_hash, headers, cache
                        )
                        currency = curr_def.get("name", "Other")
                else:
                    cost_qty = 0
                    currency = "Free"

                sale_status = sale.get("saleStatus", 0)
                reasons = [
                    failure_strings[i]
                    for i in sale.get("failureIndexes", [])
                    if 0 <= i < len(failure_strings)
                ]
                owned = bool(sale_status & 4096) or any(
                    "already" in r.lower() for r in reasons
                )

                category_name = sale_to_category.get(
                    str(sale_idx), vendor_name or vendor_subtitle or "Featured"
                )
                dedup_key = f"{item_hash}_{currency}_{cost_qty}"

                if dedup_key not in merged_items:
                    merged_items[dedup_key] = {
                        "hash": item_hash,
                        "name": item_info.get("name", "Unknown Item"),
                        "itemType": item_info.get("itemType", "Eververse Item"),
                        "classType": item_info.get("classType", "All Classes"),
                        "icon": item_info.get("icon", ""),
                        "description": item_info.get("description", ""),
                        "category": category_name,
                        "currency": currency,
                        "cost": cost_qty,
                        "owned": owned,
                    }
                elif owned:
                    merged_items[dedup_key]["owned"] = True

    save_cache(cache)

    items_list = sorted(
        merged_items.values(),
        key=lambda x: (x["currency"] != "Bright Dust", x["owned"], x["category"], x["name"]),
    )

    OUTPUT_FILE.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "updatedAt": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
        "currencies": currency_balances,
        "currencyIcons": currency_icons,
        "items": items_list,
    }
    OUTPUT_FILE.write_text(json.dumps(payload, indent=2), encoding="utf-8")

    ntfy_topic = os.environ["NTFY_TOPIC"].strip()
    pages_url = "https://rogodevs.github.io/ev-ping/"
    unowned_bd = [
        i for i in items_list if i["currency"] == "Bright Dust" and not i["owned"]
    ]

    if unowned_bd:
        counts = {}
        for item in unowned_bd:
            grp = get_item_group(item)
            counts[grp] = counts.get(grp, 0) + 1

        lines = []
        for grp in GROUP_ORDER:
            cnt = counts.get(grp, 0)
            if cnt > 0:
                label = SINGULAR_LABELS[grp] if cnt == 1 else grp
                lines.append(f"• {cnt} {label}")

        preview = "\n".join(lines)
        item_word = "Item" if len(unowned_bd) == 1 else "Items"
        title = f"Eververse: {len(unowned_bd)} Unowned Bright Dust {item_word}"
    else:
        preview = "No unowned Bright Dust items today. Tap to view full store."
        title = "Eververse Daily Reset"

    requests.post(
        f"https://ntfy.sh/{ntfy_topic}",
        data=preview.encode("utf-8"),
        headers={
            "Title": title,
            "Click": pages_url,
            "Tags": "sparkles,shopping_bags",
        },
        timeout=20,
    )


if __name__ == "__main__":
    main()
