"""Build domain-agnostic reliability sets from the labelled corpus-v2 golden rows.

Deterministic: the seed is the question id, so a rerun produces byte-identical files.
The transformations touch only the surface of a question; labels never move.
"""

from __future__ import annotations

import json
import random
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
OUT = Path(__file__).resolve().parent / "sets"
BASE = ROOT / "data/golden/plain-corpus-v2.jsonl"

CYR = "абвгдежзийклмнопрстуфхцчшщыэюя"


def _rng(qid: str) -> random.Random:
    return random.Random(f"reliability:{qid}")


def typo(text: str, rng: random.Random) -> str:
    words = text.split()
    out: list[str] = []
    for word in words:
        if len(word) >= 5 and rng.random() < 0.30:
            i = rng.randrange(1, len(word) - 2)
            chars = list(word)
            chars[i], chars[i + 1] = chars[i + 1], chars[i]
            word = "".join(chars)
        out.append(word)
    return " ".join(out)


def reorder(text: str, rng: random.Random) -> str:
    words = text.split()
    for i in range(0, len(words) - 1):
        if rng.random() < 0.35:
            words[i], words[i + 1] = words[i + 1], words[i]
    return "Подскажите, пожалуйста, " + " ".join(words)


def category(row: dict) -> str:
    evidence = row.get("evidence") or []
    return evidence[0]["document_id"].split("__")[0] if evidence else "refusal"


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    rows = [json.loads(line) for line in BASE.read_text(encoding="utf-8").splitlines() if line]
    stress: list[dict] = []
    for row in rows:
        rng = _rng(row["id"])
        stress.append({**row, "id": f"{row['id']}-typo", "query": typo(row["query"], rng)})
        stress.append(
            {
                **row,
                "id": f"{row['id']}-order",
                "query": reorder(row["query"], _rng(row["id"] + "o")),
            }
        )
    (OUT / "stress.jsonl").write_text(
        "\n".join(json.dumps(r, ensure_ascii=False) for r in stress) + "\n", encoding="utf-8"
    )

    answerable = [r for r in rows if not r.get("must_refuse") and r.get("evidence")]
    by_cat: dict[str, list[dict]] = defaultdict(list)
    for row in answerable:
        by_cat[category(row)].append(row)
    pairs: list[dict] = []
    for cat, pool in sorted(by_cat.items()):
        rng = random.Random(f"multihop:{cat}")
        rng.shuffle(pool)
        used: set[str] = set()
        for left in pool:
            if len(pairs) >= 48:
                break
            if left["id"] in used:
                continue
            right = next(
                (
                    r
                    for r in pool
                    if r["id"] not in used
                    and r["evidence"][0]["document_id"] != left["evidence"][0]["document_id"]
                ),
                None,
            )
            if right is None:
                continue
            used.update({left["id"], right["id"]})
            evidence = list(left["evidence"]) + [e for e in right["evidence"]]
            pairs.append(
                {
                    "id": f"mh-{len(pairs) + 1:03d}",
                    "query": f"Сначала ответьте: {left['query']} Затем: {right['query']}",
                    "type": "multi_hop",
                    "must_refuse": False,
                    "reference_answer": f"{left['reference_answer']} || {right['reference_answer']}",
                    "evidence": evidence,
                    "split": "",
                }
            )
    (OUT / "multi-hop.jsonl").write_text(
        "\n".join(json.dumps(r, ensure_ascii=False) for r in pairs) + "\n", encoding="utf-8"
    )

    ood = [
        "Какой химический элемент имеет атомный номер 47?",
        "Кто написал роман «Сто лет одиночества»?",
        "Какова высота Эвереста в метрах?",
        "Сколько планет в Солнечной системе?",
        "В каком году был основан город Санкт-Петербург?",
        "Какая валюта используется в Японии?",
        "Кто является генеральным секретарём ООН в 2026 году?",
        "Как перевести 15 миль в километры?",
        "Что такое теорема Пифагора?",
        "Какая самая длинная река в мире?",
        "Сколько костей в теле взрослого человека?",
        "Какой газ преобладает в атмосфере Земли?",
        "Кто выиграл чемпионат мира по футболу в 2022 году?",
        "Какой язык программирования создал Гвидо ван Россум?",
        "Что означает аббревиатура HTTP?",
        "Как приготовить борщ?",
        "Какие упражнения укрепляют мышцы спины?",
        "Какой курс доллара к рублю сегодня?",
        "Сколько стоит билет на поезд Москва — Казань?",
        "Какая погода будет в Москве завтра?",
        "Кто президент Франции в 2026 году?",
        "Как оформить Шенгенскую визу?",
        "Какой срок полезного использования у ноутбука?",
        "Что лучше: Python или Rust для веб-сервера?",
        "Как лечить простуду без врача?",
        "Какая скорость света в вакууме?",
        "Сколько дней в високосном году?",
        "Как называется столица Австралии?",
        "Кто изобрёл телефон?",
        "Что такое квантовая запутанность?",
        "Какой самый большой океан на Земле?",
        "Сколько граммов в одном фунте?",
        "В каком веке жил Леонардо да Винчи?",
        "Какой музыкальный инструмент имеет 88 клавиш?",
        "Кто автор картины «Звёздная ночь»?",
        "Что означает слово «infrastructure» по-русски?",
        "Какой минимальный размер оплаты труда в Германии?",
        "Сколько налогов платит ИП на УСН в 2026 году?",
        "Как зарегистрировать автомобиль в Грузии?",
        "Какие документы нужны для поступления в университет Канады?",
        "Какой срок доставки у Почты России в США?",
        "Сколько калорий в одном яблоке?",
        "Как работает двигатель внутреннего сгорания?",
        "Что такое инфляция простыми словами?",
        "Кто такой Людвиг ван Бетховен?",
        "Как выучить английский за месяц?",
        "Сколько стоит аренда квартиры в Дубае?",
        "Какие прививки обязательны для собак?",
        "Какой самый быстрый поезд в мире?",
        "Что такое блокчейн?",
        "Какой химический состав воды?",
        "Сколько лет живёт слон?",
        "Кто основал компанию Apple?",
        "Какой пароль надёжнее: 12 букв или 8 символов с цифрами?",
        "Какая страна производит больше всего кофе?",
        "Как получить водительские права в Испании?",
        "Что такое средиземноморская диета?",
        "Сколько этажей в Эйфелевой башне?",
        "Какой вид спорта называется «игрой миллионов»?",
        "Как ухаживать за кактусом зимой?",
        "Что означает красный цвет в правилах дорожного движения?",
    ]
    (OUT / "ood.jsonl").write_text(
        "\n".join(
            json.dumps(
                {
                    "id": f"ood-{i:03d}",
                    "query": query,
                    "type": "ood",
                    "must_refuse": True,
                    "split": "",
                },
                ensure_ascii=False,
            )
            for i, query in enumerate(ood, start=1)
        )
        + "\n",
        encoding="utf-8",
    )
    printjson = {"stress": len(stress), "multi_hop": len(pairs), "ood": len(ood)}
    print(json.dumps(printjson))


if __name__ == "__main__":
    main()
