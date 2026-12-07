"""Lookups read from Keyword_Master.xlsx (the Keyword Master).

Data Contract v1, rule 4.4: product_family, subcategory, macro_category and
supplier come from the Keyword Master. This module reads the workbook at run
time and says how its rows are matched against text. Categories, product terms,
suppliers and their aliases are all the workbook's; the one alias kept here is
used only while the workbook does not list that wording itself.

From the 2026-11-01 edition the Component_Taxonomy sheet's column C ("Lead Time
Table Subcategory") is read as well, per Canonical Term, for the event and
product-family tables (contract 5.2, 6.4). Keyword_Master's column K ("Affects
Category", same edition) is not read: section 8.2, item 17 is still open.
"""
import re
from collections import namedtuple
from datetime import datetime
from pathlib import Path

import pandas as pd

UNMAPPED = "Unmapped"
# Subcategories whose terms only apply when nothing more specific is named (Keyword Master README, Fallback Rule).
FALLBACK_SUBCATEGORIES = {"Memory (general)", "Passives (general)"}
# Single generic keywords inside a specific Level 2 that follow the same rule (README, Fallback Rule, 2026-10-23).
FALLBACK_FAMILIES = {"Storage solutions"}

# Wordings the articles use that the workbook may not list yet. An entry is used
# only if the workbook has no keyword or synonym with the same spelling.
ENTITY_ALIASES = {
    "nand": ("NAND Flash", "NAND written on its own ('SanDisk NAND', 'NAND production capacity'); the workbook lists NAND only inside longer terms"),
    "tlc": ("NAND Flash", "Contract rule 4.4 alias example '512Gb TLC wafers'"),
}
# Used only when the Suppliers sheet has no alias column (editions before 2026-10-04).
SUPPLIER_ALIAS_FALLBACK = {"SK hynix": "SK Hynix", "Nvidia": "NVIDIA", "Taiwan Semiconductor Manufacturing": "TSMC"}

Match = namedtuple("Match", "family subcategory category term kind ad_weight")
# Level 1 category -> the Suppliers sheet's Supplier Group that makes it (rule 4.4, item 4).
CATEGORY_SUPPLIER_GROUP = {"Memory": "Memory", "Semiconductors": "Semiconductor", "Passives": "Passives",
                           "Printed Circuit Boards": "PCB"}


def normalise(text):
    """Lower case, hyphens read as spaces, single spaces."""
    return re.sub(r"\s+", " ", re.sub(r"[-‐‑–]", " ", str(text).lower())).strip()


def term_pattern(term):
    """Whole-word pattern on normalised text; singular and plural both match."""
    words = normalise(term)
    stem = words[:-1] if len(words) > 3 and words.endswith("s") and not words.endswith("ss") else words
    return re.compile(rf"(?<![a-z0-9]){re.escape(stem)}(?:s|es)?(?![a-z0-9])")


def split_terms(cell):
    return [t.strip() for t in re.split(r"[;\n]", str(cell)) if t.strip()] if isinstance(cell, str) else []


def supplier_pattern(term):
    """Whole-word supplier spelling. The workbook's rule (README, Change Log): a term of
    three letters or fewer (TI, TSC, ADI, WDC, ZDT) is matched case-sensitively."""
    flags = 0 if len(re.sub(r"[^A-Za-z]", "", term)) <= 3 else re.IGNORECASE
    return re.compile(rf"(?<![A-Za-z0-9]){re.escape(term)}(?![A-Za-z0-9])", flags)


class Taxonomy:
    def __init__(self, path):
        self.path = Path(path)
        self.modified = datetime.fromtimestamp(self.path.stat().st_mtime)
        book = pd.ExcelFile(path)
        self.sheet_names = book.sheet_names
        master = book.parse("Keyword_Master")
        self.master = master
        self.suppliers_sheet = book.parse("Suppliers")
        # --- Component_Taxonomy, column C "Lead Time Table Subcategory" (edition 2026-11-01; "Level 3", empty, before):
        # the lead-time table's Sub Category per Canonical Term, taken as written ("Flash memory", "No lead-time data",
        # "Ceramic Capacitors (MLCC); Tantalum Capacitors" stay whole). Missing column or blank cell: no entry.
        self.lead_time_table_subcategory = {}
        if "Component_Taxonomy" in book.sheet_names:
            components = book.parse("Component_Taxonomy")
            lead_column = next((col for col in components.columns if str(col).strip().lower().startswith("lead time table")), None)
            if lead_column is not None:
                for term, value in zip(components["Canonical Term"], components[lead_column]):
                    if isinstance(term, str) and term.strip() and isinstance(value, str) and value.strip():
                        self.lead_time_table_subcategory[term.strip()] = value
        self.readme = {str(row[0]): str(row[1]) for row in book.parse("README", header=None).itertuples(index=False)
                       if len(row) > 1 and isinstance(row[1], str)}
        controlled = book.parse("Controlled_Values")
        self.controlled = {field: list(group["Allowed Value"]) for field, group in controlled.groupby("Controlled Field", sort=False)}
        included = master[master["Include / Exclude"] == "Include"]
        self.excluded_terms = [term_pattern(t) for row in master[master["Include / Exclude"] == "Exclude"].itertuples(index=False)
                               for t in [row[3]] + split_terms(row[4])]

        # --- Entity layer: product_family (Canonical Keyword), subcategory (Level 2), macro_category (Level 1)
        entity = included[included.Layer == "Entity"]
        self.entity = entity
        self.categories = list(dict.fromkeys(entity.Category))
        self.subcategories = dict(zip(entity.Subcategory, entity.Category))
        self.entity_terms = []      # (pattern, Match, order)
        keyword_row, listed = {}, set()
        for order, row in enumerate(entity.itertuples(index=False)):
            _, category, subcategory, keyword, synonyms, _, weight = row[:7]
            keyword_row[keyword] = (category, subcategory, weight)
            for term, kind in [(keyword, "Keyword")] + [(s, "Synonym") for s in split_terms(synonyms)]:
                listed.add(normalise(term))
                self.entity_terms.append((term_pattern(term), Match(keyword, subcategory, category, term, kind, weight), order))
        self.aliases_used = {}
        for alias, (target, why) in ENTITY_ALIASES.items():
            if normalise(alias) in listed or target not in keyword_row:
                continue                                  # the workbook lists it now
            category, subcategory, weight = keyword_row[target]
            self.aliases_used[alias] = (target, why)
            self.entity_terms.append((term_pattern(alias), Match(target, subcategory, category, alias, "Alias", weight), len(self.entity_terms)))

        # --- Driver layer: only to show which Unmapped entities name a term the workbook files as a driver
        driver = included[included.Layer == "Driver"]
        self.driver_terms = [(term_pattern(term), row[1], row[3]) for row in driver.itertuples(index=False)
                             for term in [row[3]] + split_terms(row[4])]

        # --- Suppliers sheet: Supplier and Aliases columns (contract rule 4.4, item 4)
        self.suppliers = {}          # supplier as the sheet writes it -> {"groups", "terms", "notes"}
        sheet = self.suppliers_sheet[self.suppliers_sheet["Include / Exclude"] == "Include"]
        self.alias_column = next((col for col in sheet.columns if str(col).strip().lower().startswith("alias")), None)
        confuse_column = next((col for col in sheet.columns if "confuse" in str(col).lower()), None)
        self.suppliers_have_alias_column = self.alias_column is not None
        for row in sheet.to_dict("records"):
            name = str(row["Supplier"]).strip()
            entry = self.suppliers.setdefault(name, {"groups": [], "terms": [], "notes": []})
            entry["groups"].append(row["Supplier Group"])
            if confuse_column and isinstance(row[confuse_column], str):
                entry["notes"].append(row[confuse_column])
            if self.alias_column:
                # "Samsung (SEMCO)" and "Kemet/Yageo" never appear as written: their aliases carry the match.
                terms = ([] if re.search(r"[(/]", name) else [name]) + \
                        ([t.strip() for t in re.split(r"[;\n]", row[self.alias_column]) if t.strip()] if isinstance(row[self.alias_column], str) else [])
            else:
                terms = [p.strip() for p in re.sub(r"\s*\(.*?\)", "", name).split("/")] + re.findall(r"\((.*?)\)", name)
            for term in terms:
                term = term.rstrip(".")
                if term and term not in entry["terms"]:
                    entry["terms"].append(term)
        self.alias_fallback_used = {}
        if not self.suppliers_have_alias_column:
            for alias, name in SUPPLIER_ALIAS_FALLBACK.items():
                if name in self.suppliers:
                    self.suppliers[name]["terms"].append(alias)
                    self.alias_fallback_used[alias] = name
        self.supplier_patterns = [(supplier_pattern(term), name, term) for name, entry in self.suppliers.items() for term in entry["terms"]]

    # ------------------------------------------------------------------ entity (rule 4.4, items 1-3)
    def classify_entity(self, raw_entity):
        """Longest Keyword Master term found in the entity, or None (then Unmapped)."""
        text = normalise(raw_entity)
        if any(p.search(text) for p in self.excluded_terms):
            return None
        best = None
        for pattern, match, order in self.entity_terms:
            found = pattern.search(text)
            if found:
                # A general term (FALLBACK_SUBCATEGORIES) is used only when no specific term matches:
                # "DDR4 memory" stays DDR although "memory" is the longer word.
                generic = match.subcategory in FALLBACK_SUBCATEGORIES or match.family in FALLBACK_FAMILIES
                key = (generic, -len(found.group(0)), order)
                if best is None or key < best[0]:
                    best = (key, match)
        return best[1] if best else None

    def driver_term_in(self, text):
        """(driver category, canonical keyword) of the first Driver-layer term named in the text, or None."""
        text = normalise(text)
        found = [(m.start(), category, keyword) for pattern, category, keyword in self.driver_terms
                 for m in [pattern.search(text)] if m]
        return min(found)[1:] if found else None

    # ------------------------------------------------------------------ supplier (rule 4.4, item 4)
    def first_supplier(self, text):
        """(supplier, spelling found) named first in the text; the longest spelling when two start at the same place."""
        found = [(m.start(), -len(m.group(0)), name, m.group(0)) for pattern, name, term in self.supplier_patterns
                 for m in [pattern.search(str(text))] if m]
        return min(found)[2:] if found else (None, None)

    def suppliers_in_order(self, text):
        """Every supplier named in the text, in order of first appearance: [(supplier, spelling)]."""
        found = sorted((m.start(), -len(m.group(0)), name, m.group(0)) for pattern, name, term in self.supplier_patterns
                       for m in pattern.finditer(str(text)))
        seen, out = set(), []
        for _, _, name, spelling in found:
            if name not in seen:
                seen.add(name)
                out.append((name, spelling))
        return out

    def supplier(self, raw_entity, evidence, macro_category=None):
        """(supplier, where it was found, spelling). raw_entity first, then evidence; none gives null.

        In the evidence, a company counts only when the Suppliers sheet lists it in the group that
        makes the record's category (Data Contract v1.4, rule 4.4 item 4, 2026-10-25): in "Nvidia's
        server hike may push HBM prices up" Nvidia is a buyer of HBM, so the record gets no supplier."""
        name, spelling = self.first_supplier(raw_entity)
        if name:
            return name, "raw_entity", spelling
        group = CATEGORY_SUPPLIER_GROUP.get(macro_category)
        for name, spelling in self.suppliers_in_order(evidence):
            if group is None or group in self.suppliers[name]["groups"]:
                return name, "evidence", spelling
        return None, None, None
