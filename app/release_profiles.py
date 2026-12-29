"""Reviewed, opt-out material lists distributed with the program.

Never populate this catalog by scanning operator files or experiment records.
The IDs and bottle order are immutable. New lists require separate approval.
"""

# An odor ID is not a row number. The source table skips O12 between batches.
RELEASE_PROFILES = {
    "v20261223_204002_40150c71": {
        "name": "预实验 V1.0",
        "saved_at": "2026-12-23T20:40:02+08:00",
        "rows": (
            ("O01", "甜橙", "50%"),
            ("O02", "粪臭素", "10%"),
            ("O03", "愈创木酚", "1%"),
            ("O04", "雪松", "50%"),
            ("O05", "铃兰", "70%"),
            ("O06", "丁酸", "0.1%"),
            ("O07", "巧克力", "100%"),
            ("O08", "异戊酸", "0.1%"),
            ("O09", "玫瑰", "5%"),
            ("O10", "丁醇", "7%"),
            ("O11", "葡萄", "5%"),
            ("O13", "薰衣草", "5%"),
            ("O14", "Citral（柠檬）", "50%"),
            ("O15", "庚醛", "1%"),
            ("O16", "DMTS", "0.5%"),
            ("O17", "三甲胺", "0.5%"),
            ("O18", "水杨酸甲酯（冬青）", "2%"),
            ("O19", "香叶醇（Geraniol）", "100%"),
        ),
    },
}
