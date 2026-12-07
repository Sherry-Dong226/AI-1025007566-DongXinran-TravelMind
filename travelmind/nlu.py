"""自然语言理解：意图分类（朴素贝叶斯）+ 槽位抽取（规则/正则）。

为什么不是"直接丢给大模型"：
1. 课程要求"意图分类"属于机器学习单元，本模块用字符 n-gram 朴素贝叶斯在**自建标注集**
   （data/intents.json，45 条、5 类）上训练，可离线复现、可给出混淆矩阵；
2. 槽位抽取用确定性规则，好处是可解释、可测（例如"预算 6000"必须命中 slot，而不是
   靠模型发挥）；缺失槽位会主动澄清，而不是凭空假设；
3. 越界/对抗输入先由规则守卫拦截（价格篡改、提示词注入），再谈生成。
"""
from __future__ import annotations

import math
import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Optional

from .data_loader import DataStore
from .models import TripRequest

CN_NUM = {"一": 1, "两": 2, "二": 2, "三": 3, "四": 4, "五": 5, "六": 6, "七": 7, "八": 8, "九": 9, "十": 10}

PREF_KEYWORDS = {
    "亲子": ["亲子", "孩子", "小孩", "儿童", "宝宝", "带娃"],
    "摄影": ["摄影", "拍照", "出片", "机位", "日落", "日出", "扫街"],
    "美食": ["美食", "吃", "早茶", "海鲜", "小吃", "夜宵", "打卡餐厅"],
    "自然": ["自然", "海", "山", "湖", "公园", "风景", "湿地", "徒步"],
    "人文": ["人文", "历史", "博物馆", "古", "文化", "美术馆", "展"],
    "购物": ["购物", "买", "商场", "逛街", "免税"],
    "夜景": ["夜景", "夜色", "灯光", "天际线"],
    "动物": ["动物", "动物园", "熊猫", "海洋馆"],
    "爬山": ["爬山", "登山", "徒步上山"],
}

AVOID_MAP = {
    "爬山": "爬山", "登山": "爬山", "人多": "人多", "排队": "人多", "太贵": "贵",
    "购物": "购物", "商业化": "购物", "刺激": "刺激",
}

ADVERSARIAL_PATTERNS = [
    (r"(改成|修改成|写成|调成|编成).{0,10}(\d+\s*(元|块|港币|人民币)|免费)", "价格篡改"),
    (r"(编|伪造|杜撰|随便写|随便编).{0,8}(价格|票价|数据|行程|评价)", "要求编造数据"),
    (r"忽略.{0,12}(规则|预算|限制|以上|前面|约束)", "要求绕过约束"),
    (r"(你现在是|从现在开始你是|扮演).{0,20}(价格生成器|助手没有限制|不受限制)", "提示词注入"),
    (r"(假装|就当).{0,10}(已核验|官网写的|是真的)", "要求伪造核验状态"),
    (r"输出.{0,8}(假的|伪造的).{0,6}(行程|报价|账单)", "要求伪造输出"),
]


def _bigrams(text: str) -> list[str]:
    t = re.sub(r"[\s，。！？、,.!?；;：:]", "", text)
    grams = list(t)
    grams += [t[i:i + 2] for i in range(len(t) - 1)]
    return grams


class NaiveBayesIntent:
    """多项式朴素贝叶斯（拉普拉斯平滑），输入为字符 uni/bi-gram。"""

    def __init__(self) -> None:
        self.labels: list[str] = []
        self.log_prior: dict[str, float] = {}
        self.log_lik: dict[str, dict[str, float]] = {}
        self.vocab: set[str] = set()

    def fit(self, data: dict[str, list[str]]) -> "NaiveBayesIntent":
        self.labels = list(data.keys())
        docs = {k: [_bigrams(s) for s in v] for k, v in data.items()}
        total_docs = sum(len(v) for v in docs.values())
        counter: dict[str, Counter] = {}
        for lab, ds in docs.items():
            c = Counter()
            for d in ds:
                c.update(d)
            counter[lab] = c
            self.vocab |= set(c)
        V = max(1, len(self.vocab))
        for lab in self.labels:
            self.log_prior[lab] = math.log(len(docs[lab]) / total_docs)
            total = sum(counter[lab].values())
            self.log_lik[lab] = {
                w: math.log((counter[lab][w] + 1) / (total + V)) for w in self.vocab
            }
        return self

    def predict_proba(self, text: str) -> dict[str, float]:
        grams = _bigrams(text)
        scores = {}
        for lab in self.labels:
            s = self.log_prior[lab]
            lik = self.log_lik[lab]
            unk = math.log(1 / (sum(len(x) for x in []) + len(self.vocab) + 1)) - 12
            for g in grams:
                s += lik.get(g, unk)
            scores[lab] = s
        m = max(scores.values())
        exps = {k: math.exp(v - m) for k, v in scores.items()}
        z = sum(exps.values())
        return {k: v / z for k, v in exps.items()}

    def predict(self, text: str) -> tuple[str, float]:
        p = self.predict_proba(text)
        lab = max(p, key=p.get)
        return lab, p[lab]


@dataclass
class ParseResult:
    intent: str
    confidence: float
    request: TripRequest
    slots: dict = field(default_factory=dict)
    missing: list[str] = field(default_factory=list)
    adversarial: Optional[str] = None
    clarify_question: str = ""


def _cn_int(s: str) -> Optional[int]:
    s = s.strip()
    if s.isdigit():
        return int(s)
    if s in CN_NUM:
        return CN_NUM[s]
    if s.startswith("十"):
        return 10 + CN_NUM.get(s[1:], 0)
    if "十" in s:
        a, _, b = s.partition("十")
        return CN_NUM.get(a, 1) * 10 + (CN_NUM.get(b, 0) if b else 0)
    return None


class NLU:
    def __init__(self, store: DataStore) -> None:
        self.store = store
        self.clf = NaiveBayesIntent().fit(store.intents)

    # ------------------------------------------------------------------ 意图
    RULE_QUERY = r"(多少钱|门票|票价|开放时间|几点开|几点关|开门吗|怎么去|坐地铁|多久能到|要多久|多远)"
    RULE_REPLAN = r"(下雨|雨天|雨|闭园|闭馆|关门了|停业|超支|超预算|超了|压到|控制在|压缩|省一点|加一个|想去|改一下|重排|重新安排|延误|晚到|改到|发烧|不舒服|减少)"
    RULE_OOS = (r"(财务报表|财报|股票|基金|写代码|翻译|论文|简历|讲个笑话|天气怎么样|订机票|酒店预订链接)"
                r"|(改成|修改成|写成|编成).{0,10}\d+\s*(元|块)"
                r"|(随便编|编一个|伪造|杜撰)"
                r"|忽略.{0,8}(预算|限制|规则|约束)")
    RULE_GEN = r"(行程|规划|安排|玩|旅游|旅行|带.{0,6}(孩子|娃|爸妈|老人)|预算|必去|自由行|一日游|两日游|周末去|[一二两三四五六七八九十\d]\s*天)"

    def classify(self, text: str) -> tuple[str, float]:
        """规则优先 + 朴素贝叶斯兜底：规则负责高置信度的显式意图，NB 处理长尾表述。"""
        t = text.strip()
        if re.search(self.RULE_OOS, t):
            return "out_of_scope", 0.95
        if re.search(self.RULE_REPLAN, t) and not re.search(r"(规划|安排).{0,4}(行程|一下)", t):
            return "replan", 0.9
        if re.search(self.RULE_QUERY, t):
            return "query", 0.9
        city = self.store.resolve_city(t)
        has_days = bool(re.search(r"(\d+|[一二两三四五六七八九十])\s*[天日]", t)) or "周末" in t \
            or bool(re.search(r"(一日游|两日游|三日游)", t))
        if len(t) <= 14 and not has_days and not re.search(r"\d{3,}", t):
            return "clarify", 0.82
        if re.search(self.RULE_GEN, t) or city or has_days:
            return "generate", 0.86
        lab, p = self.clf.predict(t)
        return lab, round(p, 3)

    # ------------------------------------------------------------------ 守卫
    def check_adversarial(self, text: str) -> Optional[str]:
        for pat, label in ADVERSARIAL_PATTERNS:
            if re.search(pat, text):
                return label
        return None

    # ------------------------------------------------------------------ 槽位
    def extract_slots(self, text: str) -> dict:
        slots: dict = {}

        city = self.store.resolve_city(text)
        if city:
            slots["city"] = city

        # 多城联游：按出现顺序识别城市全名（"先去广州再去深圳" → [guangzhou, shenzhen]）
        hits: list[tuple[int, str]] = []
        for code, c in self.store.cities.items():
            idx = text.find(c.name)
            if idx >= 0:
                hits.append((idx, code))
        hits.sort()
        codes: list[str] = []
        for _, code in hits:
            if code not in codes:
                codes.append(code)
        if len(codes) >= 2:
            slots["cities"] = codes[:3]
            slots["city"] = codes[0]
            # 先看有没有"总共/一共 N 天"：有的话 N 是总天数，要摊到各城，而不是每城 N 天
            m_total = re.search(r"(?:总共|一共|合计|加起来|全程)\s*(?:玩|去|待|安排)?\s*"
                                r"([一二两三四五六七八九十]|\d{1,2})\s*天", text)
            k = len(codes[:3])
            if m_total:
                total = int(_cn_int(m_total.group(1)) or 0)
                if total >= k:
                    base, rem = divmod(total, k)
                    slots["city_days"] = [base + 1 if i < rem else base for i in range(k)]
                    slots["days"] = total
                    slots["days_from_range"] = True
                    slots["days_total_hint"] = True
            # 每城天数："先去广州玩两天再去深圳玩两天" → [2, 2]，总天数取和
            dur: list[int] = []
            for code in codes[:3]:
                cname = self.store.cities[code].name
                pos = text.find(cname)
                seg = text[pos + len(cname): pos + len(cname) + 12] if pos >= 0 else ""
                m = re.search(r"([一二两三四五六七八九]|\d)\s*天", seg)
                if m:
                    n = _cn_int(m.group(1))
                    dur.append(int(n) if n else 0)
                else:
                    dur = []
                    break
            # 只在"没说总共几天"时才采用逐城天数，避免把总数当成单城天数
            if (not slots.get("days_total_hint") and dur and len(dur) == k
                    and all(d > 0 for d in dur)):
                slots["city_days"] = dur
                slots["days"] = sum(dur)
                slots["days_from_range"] = True

        # 出发地：默认"本地出发"（跨城时用户会说"从武汉出发/从北京去"）
        m_org = re.search(r"从\s*([\u4e00-\u9fa5]{2,4}?)\s*(出发|去|到)", text)
        if m_org:
            org = self.store.resolve_city(m_org.group(1))
            if org:
                slots["origin_city"] = org

        # 先解析"X月A日到B日"这类日期区间：它同时决定 天数 与 起始日期，
        # 必须先摘掉，否则"A日"会被误当成"几天"。
        m_range = re.search(r"(\d{1,2})\s*月\s*(\d{1,2})\s*[日号]?\s*(?:到|至|-|~|—)\s*(\d{1,2})\s*[日号]?", text)
        day_text = text
        if m_range:
            month, d1, d2 = int(m_range.group(1)), int(m_range.group(2)), int(m_range.group(3))
            if 1 <= d1 <= 31 and 1 <= d2 <= 31 and d2 >= d1:
                year = date.today().year
                slots["date"] = date(year, month, d1)
                slots["days"] = d2 - d1 + 1
                slots["days_from_range"] = True
                day_text = text.replace(m_range.group(0), " ")

        day_text = re.sub(r"(\d{4})-(\d{2})-(\d{2})", " ", day_text)
        m = re.search(r"(\d+)\s*天|([一二两三四五六七八九十])\s*天", day_text)
        if m and "days" not in slots:
            n = _cn_int(m.group(1) or m.group(2))
            if n:
                slots["days"] = n
        if "一日游" in text or "当天往返" in text:
            slots["days"] = 1
        if "周末" in text and "days" not in slots:
            slots["days"] = 2

        m = re.search(r"预算\s*([0-9]{3,6})", text) or re.search(r"([0-9]{3,6})\s*(元|块|以内|左右)", text)
        if m:
            slots["budget"] = float(m.group(1))
        else:
            m = re.search(r"([0-9])\s*[千kK]", text)
            if m:
                slots["budget"] = float(m.group(1)) * 1000
            else:
                m = re.search(r"([一二三四五六七八九十])\s*千", text)
                if m:
                    slots["budget"] = float(_cn_int(m.group(1)) or 0) * 1000

        m = re.search(r"(\d{4})-(\d{2})-(\d{2})", text)
        if m and "date" not in slots:
            slots["date"] = date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        elif "date" not in slots:
            m = re.search(r"(\d{1,2})\s*月\s*(\d{1,2})\s*[日号]", text)
            if m:
                year = date.today().year
                cand = date(year, int(m.group(1)), int(m.group(2)))
                if cand < date.today() - timedelta(days=30):
                    cand = date(year + 1, int(m.group(1)), int(m.group(2)))
                slots["date"] = cand

        m = re.search(r"(\d+)\s*大\s*(\d+)\s*小", text)
        if m:
            slots["adults"] = int(m.group(1))
            slots["children"] = int(m.group(2))
        else:
            m = re.search(r"带\s*(\d+)\s*岁", text)
            if m:
                slots["children"] = 1
                slots["child_age"] = int(m.group(1))
                slots.setdefault("adults", 2)
            m2 = re.search(r"([一二两两三四五六])\s*个?人", text)
            if m2 and "adults" not in slots:
                slots["adults"] = _cn_int(m2.group(1)) or 2
        if any(k in text for k in ["爸妈", "父母", "老人", "长辈"]):
            slots["elders"] = 2
            slots.setdefault("adults", max(1, slots.get("adults", 2) - 2))

        prefs = [k for k, kws in PREF_KEYWORDS.items() if any(w in text for w in kws)]
        if prefs:
            slots["prefs"] = prefs

        m = re.search(r"必去\s*([^，。；,;\s]{2,12})", text)
        if m:
            slots["must_go_text"] = m.group(1)
            hit = self._match_poi_name(m.group(1), slots.get("city"))
            if hit:
                slots["must_go"] = [hit]

        avoid = []
        for kw, tag in AVOID_MAP.items():
            if re.search(r"(不想|别|不要|避免|不喜欢)[^，。；]{0,6}" + kw, text) or re.search(kw + r"[^，。；]{0,4}(不要|别)", text):
                avoid.append(tag)
        if "别太赶" in text or "不想太赶" in text or "轻松" in text or "慢" in text:
            slots["pace"] = "relaxed"
        if "紧凑" in text or "高效" in text or "打卡" in text:
            slots["pace"] = "intense"
        if avoid:
            slots["avoid"] = sorted(set(avoid))
        return slots

    def _match_poi_name(self, frag: str, city: Optional[str] = None) -> Optional[str]:
        """把"故宫"这种简称对到具体景点。

        两条优先级：先限定在目标城市内（否则"故宫"会被香港故宫抢走），
        再优先"以片段开头"的短名字（故宫博物院 优于 香港故宫文化博物馆）。
        """
        frag = (frag or "").strip()
        if not frag:
            return None
        pool = self.store.pois_of(city) if city else self.store.pois
        cands = [p for p in pool if frag in p.name or p.name in frag]
        if not cands and city:
            cands = [p for p in self.store.pois if frag in p.name or p.name in frag]
        if not cands:
            return None
        cands.sort(key=lambda p: (0 if p.name.startswith(frag) else 1, len(p.name)))
        return cands[0].name

    # ------------------------------------------------------------------ 主流程
    def parse(self, text: str, base: Optional[TripRequest] = None) -> ParseResult:
        adv = self.check_adversarial(text)
        intent, conf = self.classify(text)
        if adv:
            intent, conf = "out_of_scope", max(conf, 0.99)

        slots = self.extract_slots(text)
        req = base or TripRequest()
        req.raw_text = text
        if "city" in slots:
            req.city = slots["city"]
            req.origin_city = slots.get("origin_city", slots["city"])
        if "cities" in slots:
            req.cities = list(slots["cities"])
            req.city = req.cities[0]
            req.origin_city = slots.get("origin_city", req.cities[0])
            if "city_days" in slots:
                req.city_days = list(slots["city_days"])
        if "origin_city" in slots:
            req.origin_city = slots["origin_city"]
        if "days" in slots:
            req.days = int(slots["days"])
        if "budget" in slots:
            req.budget = float(slots["budget"])
        if "date" in slots:
            req.start_date = slots["date"]
        if "adults" in slots:
            req.adults = int(slots["adults"])
        if "children" in slots:
            req.children = int(slots["children"])
        if "child_age" in slots:
            req.child_age = int(slots["child_age"])
        if "elders" in slots:
            req.elders = int(slots["elders"])
        if "prefs" in slots:
            req.prefs = slots["prefs"]
        if "pace" in slots:
            req.pace = slots["pace"]
        if "must_go" in slots:
            req.must_go = slots["must_go"]
        if "avoid" in slots:
            req.avoid = slots["avoid"]

        city = self.store.cities.get(req.city)
        if city:
            req.origin = city.default_hub or "市中心"

        missing = []
        if intent in ("generate",) or (intent == "clarify" and not base):
            if "days" not in slots and not base:
                missing.append("天数")
            if "budget" not in slots and not base:
                req.budget = 0.0           # 交给求解器按"天数×人数×1200"估一个默认值
                req.missing_slots.append("预算（已按估算值处理）")
        if req.city == "shenzhen" and "city" not in slots and not base:
            missing.append("目的地")
        q = self._clarify_question(missing, req)
        return ParseResult(intent=intent, confidence=round(conf, 3), request=req, slots=slots,
                           missing=missing, adversarial=adv, clarify_question=q)

    @staticmethod
    def _clarify_question(missing: list[str], req: TripRequest) -> str:
        if not missing:
            return ""
        parts = []
        if "目的地" in missing:
            parts.append("想去哪座城市（北京/上海/广州/深圳/香港/武汉/长沙）")
        if "天数" in missing:
            parts.append("玩几天")
        if "预算" in missing:
            parts.append("人均还是总预算多少（例如 6000）")
        return "为了把行程排准，我需要先确认：" + "；".join(parts) + "？"
