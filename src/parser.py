"""Parse E.Leclerc Drive receipt PDFs into structured line-item records."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

from pypdf import PdfReader

# ---------------------------------------------------------------------------
# Data classes
# ---------------------------------------------------------------------------

@dataclass
class Item:
    description: str
    unit_price: float
    quantity: int
    total_price: float
    category: str


@dataclass
class Receipt:
    order_number: str
    order_date: date
    store: str
    items: list[Item] = field(default_factory=list)
    total: float = 0.0


# ---------------------------------------------------------------------------
# Regex patterns
# ---------------------------------------------------------------------------

# Category header, e.g. "VIANDES POISSONS (13 produits)"
RE_CATEGORY = re.compile(
    r"^([A-ZÀ-Ü][A-ZÀ-Ü\s]+?)\s*\(\d+\s+produits?\)\s*$"
)

# Item line, e.g. " 9.98 2  4.99Pavés de boeuf marinés …"
# Columns: Total TTC | Quantity | Unit price TTC | Description
RE_ITEM = re.compile(
    r"^\s*(\d+[.,]\d{2})\s+(\d+)\s+(\d+[.,]\d{2})(.+)$"
)

# Order total, e.g. "Total de la commande :  217.09"
RE_TOTAL = re.compile(
    r"Total de la commande\s*:\s*(\d+[.,]\d{2})"
)

# Date from the header, e.g. "Retrait le 27/02/26 à 13H45"
RE_DATE_SHORT = re.compile(r"Retrait le (\d{2}/\d{2}/\d{2})")

# Date from detail line, e.g. "commande n°26085763 du 26/02/2026 à 20h47"
RE_DATE_LONG = re.compile(r"commande\s+n°(\d+)\s+du\s+(\d{2}/\d{2}/\d{4})")

# Order number from the raw text ("BON DE COMMANDE\n26085763")
RE_ORDER = re.compile(r"BON DE COMMANDE\s*\n\s*(\d+)")

# Store location from the raw text
RE_STORE = re.compile(r"E\.Leclerc Drive\s+(.+)")

# Lines to skip (metadata for produce, page numbers, …)
RE_SKIP = re.compile(
    r"^(Origine\s*:|Alliances|Pays\s|Mode\s|Total TTC|www\.|Retrait|Service|"
    r"BON DE|Adresse|Tél|Villeneuve|TEMPLEUVE|Détail|RÈGLEMENT|Carte bancaire|"
    r"DÉTAIL DE MES|crédité|conditions|Données|Les conditions|Les denrées|"
    r"Pour les professionnels|Pénalités|Frais|notre site|Lors de cette|"
    r"gagné|\*\s|M\.\s|au E\.Leclerc|35 rue|59650|\d+/\d+$|Vous avez)"
)


# ---------------------------------------------------------------------------
# Parsing helpers
# ---------------------------------------------------------------------------

def _parse_price(raw: str) -> float:
    """Convert '1,49' or '1.49' → 1.49"""
    return float(raw.replace(",", "."))


def _parse_date_short(raw: str) -> date:
    """Convert 'DD/MM/YY' → date object."""
    d, m, y = raw.split("/")
    year = 2000 + int(y)
    return date(year, int(m), int(d))


def _parse_date_long(raw: str) -> date:
    """Convert 'DD/MM/YYYY' → date object."""
    d, m, y = raw.split("/")
    return date(int(y), int(m), int(d))


def _date_from_filename(path: Path) -> date | None:
    """Extract date from filename like BonDeCommande-26085763-20260227.pdf"""
    m = re.search(r"-(\d{4})(\d{2})(\d{2})\.pdf$", path.name)
    if m:
        return date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
    return None


# ---------------------------------------------------------------------------
# Main parse function
# ---------------------------------------------------------------------------

def parse_receipt(pdf_path: str | Path) -> Receipt:
    """Parse a single E.Leclerc Drive receipt PDF and return a Receipt."""
    pdf_path = Path(pdf_path)
    reader = PdfReader(str(pdf_path))

    full_text = "\n".join(
        (page.extract_text() or "") for page in reader.pages
    )

    # -- Order number --
    m_order = RE_ORDER.search(full_text)
    order_number = m_order.group(1) if m_order else pdf_path.stem

    # -- Date (try long format first, then short, then filename) --
    order_date: date | None = None
    m_long = RE_DATE_LONG.search(full_text)
    if m_long:
        order_date = _parse_date_long(m_long.group(2))
    else:
        m_short = RE_DATE_SHORT.search(full_text)
        if m_short:
            order_date = _parse_date_short(m_short.group(1))
    if order_date is None:
        order_date = _date_from_filename(pdf_path) or date.today()

    # -- Store --
    m_store = RE_STORE.search(full_text)
    store = m_store.group(1).strip() if m_store else "E.Leclerc"

    # -- Items --
    items: list[Item] = []
    current_category = "AUTRES"

    for line in full_text.splitlines():
        line = line.strip()
        if not line:
            continue

        # Check for category header
        m_cat = RE_CATEGORY.match(line)
        if m_cat:
            current_category = m_cat.group(1).strip()
            continue

        # Check for item line
        m_item = RE_ITEM.match(line)
        if m_item:
            total_price = _parse_price(m_item.group(1))
            quantity = int(m_item.group(2))
            unit_price = _parse_price(m_item.group(3))
            description = m_item.group(4).strip()
            items.append(
                Item(
                    description=description,
                    unit_price=unit_price,
                    quantity=quantity,
                    total_price=total_price,
                    category=current_category,
                )
            )
            continue

    # -- Total --
    m_total = RE_TOTAL.search(full_text)
    total = _parse_price(m_total.group(1)) if m_total else 0.0

    return Receipt(
        order_number=order_number,
        order_date=order_date,
        store=store,
        items=items,
        total=total,
    )
