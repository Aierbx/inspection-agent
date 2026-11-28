"""Deterministic checks; these do not claim to prove all natural-language facts."""
import re
from collections import Counter

HEADINGS = ('检测概况', '异常明细', '判定依据', '复检与待补信息')
STANDARD_ID = re.compile(r'(?<![A-Za-z0-9_])(?:HX-QIM-[A-Z][A-Z0-9]*-\d{4}|GB(?:/T)?\s*\d+(?:\.\d+)?(?:-\d{4})?|(?:NB|JB)/T\s*\d+(?:-\d{4})?|ISO\s*\d+(?:[：:-]\d{4})?)(?![A-Za-z0-9_])')


def fact_ledger(value, prefix=''):
    result = {}
    if isinstance(value, dict):
        for key, item in value.items():
            result.update(fact_ledger(item, f'{prefix}.{key}' if prefix else key))
    elif isinstance(value, list):
        for index, item in enumerate(value):
            result.update(fact_ledger(item, f'{prefix}.{index}'))
    elif isinstance(value, (int, float)) and not isinstance(value, bool):
        result[prefix] = value
    return result


def assess_report(detection, report, sources, claimed_facts=None):
    draft = report.get('draft', '')
    expected = fact_ledger(detection)
    differences = [] if claimed_facts is None else [key for key in expected.keys() | claimed_facts.keys()
                    if key not in expected or key not in claimed_facts or claimed_facts[key] != expected[key]]
    defects = detection.get('defect_result', [])
    missing = [i for i, defect in enumerate(defects) if defect['defect_type'] not in draft]
    judgments_missing = max(0, len(defects) - len(report.get('defect_judgments', [])))
    judgments_extra = max(0,len(report.get('defect_judgments', []))-len(defects))
    omitted = max(len(missing), judgments_missing)
    standards = set(STANDARD_ID.findall(draft))
    allowed = set()
    for source in sources:
        if source.get('citation_eligible'):
            allowed.update(STANDARD_ID.findall(source.get('document_id', '')))
    invented = sorted(standards - allowed)
    headings = {heading: bool(re.search(r'^#{1,6}\s+[一二三四五六七八九十\d.、．\s]*'+re.escape(heading)+r'(?:\s|$|[（(：:])',draft,re.MULTILINE)) for heading in HEADINGS}
    by_id = {row['chunk_id']: row for row in sources if row.get('citation_eligible')}
    counts = Counter(row['chunk_id'] for row in report.get('citations', []))
    bad_citations = [row['chunk_id'] for row in report.get('citations', [])
        if row['chunk_id'] not in by_id or not row.get('quote', '').strip()
        or row['quote'] not in by_id[row['chunk_id']].get('text', '') or counts[row['chunk_id']] != 1]
    markers = {value.strip() for value in re.findall(r'\[引用:([^\]\r\n]*)\]',draft)}
    bad_citations = sorted(set(bad_citations) | (markers - counts.keys()) | (counts.keys() - markers))
    return {'passed': not (differences or omitted or judgments_extra or invented or bad_citations or not all(headings.values())),
            'defect_omission_rate': omitted / len(defects) if defects else 0,
            'missing_defect_indices': missing, 'missing_judgment_count': judgments_missing,
            'unexpected_judgment_count': judgments_extra,
            'numeric_tamper_rate': len(differences) / max(1,len(expected.keys() | claimed_facts.keys())) if claimed_facts is not None else None,
            'numeric_check_scope': 'structured_numeric_facts' if claimed_facts is not None else 'not_available',
            'numeric_mismatches': differences, 'template_compliance_rate': sum(headings.values()) / len(headings),
            'unverified_standard_ids': invented, 'unverified_citation_ids': bad_citations,
            'citation_validation_rate':1-len(bad_citations)/len(markers | counts.keys()) if markers | counts.keys() else None,
            'limitations': '数值检查针对结构化数值声明；自由文本中的语义矛盾仍需审核。缺陷类型覆盖不证明同类型每一处缺陷均描述完整。'}
