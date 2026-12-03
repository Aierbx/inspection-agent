"""Request-local evidence applicability checks, before model exposure and citation use."""
import json
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass

report_citable_only = ContextVar('report_citable_only', default=False)


@contextmanager
def report_evidence_scope(enabled=True):
    """Keep report-only retrieval constraints local to this async task."""
    token = report_citable_only.set(enabled or report_citable_only.get())
    try:
        yield
    finally:
        report_citable_only.reset(token)

# Explicit aliases for product scopes represented by this knowledge base.
# Generic words such as steel, valve or pipe do not establish applicability.
PRODUCTS = {
    'carbon-steel-pressure-piping-spool': ('HX-QIM-PIPE', ('碳钢压力管道预制件', '碳钢管段', 'carbon-steel-pressure-piping-spool')),
    'cast-steel-pressure-valve-body': ('HX-QIM-CAST', ('铸钢承压阀体', 'cast-steel-pressure-valve-body')),
    'aluminum-diecast-housing': ('HX-QIM-ALDIE', ('铝合金压铸壳体', 'aluminum-diecast-housing')),
    'pa66-connector-housing': ('HX-QIM-PA66', ('PA66连接器外壳', 'PA66 连接器外壳', 'pa66-connector-housing')),
    'alumina-insulating-sleeve': ('HX-QIM-ALUMINA', ('氧化铝绝缘套管', '氧化铝陶瓷绝缘套管', 'alumina-insulating-sleeve')),
    'low-alloy-pressure-plate': ('HX-QIM-PLATE', ('低合金承压钢板', 'low-alloy-pressure-plate')),
    'titanium-fastener': (('HX-QIM-MVP-WORD', 'HX-QIM-STRESS-WORD', 'HX-QIM-STRESS-MD'), ('钛合金紧固件', 'TC4', 'titanium-fastener')),
    'stainless-steel-flange': (('HX-QIM-MVP-PDF', 'HX-QIM-STRESS-PDF'), ('不锈钢法兰', '316L不锈钢法兰', '304不锈钢法兰', 'stainless-steel-flange')),
}


@dataclass(frozen=True)
class EvidencePolicy:
    product: str | None
    strict: bool = True

    @classmethod
    def from_product(cls, text):
        matches = [product for product, (_, aliases) in PRODUCTS.items() if any(alias in text for alias in aliases)]
        return cls(matches[0] if len(matches) == 1 else None)

    @classmethod
    def from_messages(cls, messages):
        # Structured original detection takes precedence over later wording instructions.
        for message in messages:
            if message.get('role') != 'user':
                continue
            try:
                value = json.loads(message.get('content', ''))
            except (ValueError, TypeError):
                continue
            if isinstance(value, dict):
                detection = value.get('detection', value)
                if isinstance(detection, dict) and isinstance(detection.get('product_model'), str):
                    return cls.from_product(detection['product_model'])
        user_texts = [m.get('content', '') for m in messages if m.get('role') == 'user']
        # Inherit the latest explicit conversational product on follow-up questions.
        # A newly named unsupported product must override the old supported scope.
        for text in reversed(user_texts):
            policy = cls.from_product(text)
            if '陶瓷' in text or any(marker in text for marker in (
                '未知产品', '产品不明', '未知型号', '换成', '换为', '改为另一',
                '现在检测', '当前产品', '产品型号', '本次产品', '本次检测对象',
            )):
                ceramic_conflict = '陶瓷' in text and policy.product != 'alumina-insulating-sleeve'
                return cls(None) if not policy.product or ceramic_conflict else policy
            if policy.product:
                return policy
        text = user_texts[-1] if user_texts else ''
        policy = cls.from_product(text)
        if policy.product or any(word in text for word in ('陶瓷', '验收', '合格', '判定', '缺陷是否', '放行')):
            return policy
        # Generic document lookups may read references without implying that
        # their thresholds apply to an unidentified current product.
        return cls(None, strict=False)

    def applicable(self, source):
        metadata = source.get('metadata', source)
        if source.get('is_demo') or metadata.get('is_demo'):
            return False
        product = metadata.get('applicable_product')
        family = metadata.get('manual_family')
        if not self.product or not product or not family:
            return False
        allowed = PRODUCTS[self.product][0]
        allowed_families = {allowed} if isinstance(allowed, str) else set(allowed)
        return product == self.product and family in allowed_families

    def sanitize(self, name, result):
        if result.get('is_demo') or name == 'get_defect_standard':
            return {'success': False, 'error': 'evidence_excluded'}
        if name != 'search_knowledge_base_tool' or not result.get('success'):
            return result
        historical = result.get('mode') == 'history'
        chunks = []
        for chunk in result.get('top_k_chunks', []):
            if chunk.get('is_demo') or chunk.get('metadata', {}).get('is_demo'):
                continue
            applies = self.applicable(chunk)
            if applies or historical or not self.strict:
                eligible = bool(chunk.get('citation_eligible') and applies and not historical)
                if report_citable_only.get() and not eligible:
                    continue
                chunks.append({**chunk, 'citation_eligible': eligible,
                               'applicability': 'current_product' if applies else 'reference_only_not_acceptance'})
        return {**result, 'top_k_chunks': chunks, 'evidence_policy': 'Only applicable current evidence may support acceptance; missing evidence requires review.'}
