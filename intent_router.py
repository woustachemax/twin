import difflib
import json
import re

import llm_providers
import research_search
import travel_search

DEFAULT_FORM = "10-K"
CLASSIFY_TIMEOUT = 20
CLASSIFY_TOKENS = 48
OLLAMA_CHAT_URL = llm_providers.OLLAMA_TAGS_URL.rsplit("/", 1)[0] + "/chat"

FILLER_RE = re.compile(
    r"^(?:(?:hey|hi|hello|ok|okay|yo)\b[\s,!]*)?(?:twin\b[\s,!:]*)?"
    r"(?:(?:can|could|would|will)\s+you\s+)?(?:please\s+)?"
    r"(?:i\s+(?:want|need|would\s+like|'d\s+like)\s+(?:you\s+)?to\s+)?(?:let'?s\s+)?(?:please\s+)?",
    re.I,
)
TRAILING_RE = re.compile(r"(?:\s+(?:please|for\s+me|now|thanks|thank\s+you))+$", re.I)
KEYWORDS = (
    "persona", "personas", "personality", "inbox", "calendar", "schedule", "agenda",
    "screen", "voice", "settings", "document", "flights", "email", "emails", "summarize", "unread",
)
LEAD_VERB_RE = re.compile(
    r"^(?:look\s+up|lookup|check(?:\s+out)?|find|get|fetch|show(?:\s+me)?|pull(?:\s+up)?|give\s+me|open|tell\s+me)\s+",
)
FORM_RE = re.compile(rf"\b({research_search.FORM_TOKEN_SRC})\b", re.I)
SEC_STRONG_RE = re.compile(r"\b(?:sec|edgar|10-?k|10-?q|8-?k|def\s*14a|s-?1)\b")
SEC_CUE_RE = re.compile(
    r"\b(?:sec|edgar|filings?|filed|10-?k|10-?q|8-?k|annual\s+report|quarterly\s+report|proxy|s-?1)\b",
)
SEC_COMPANY_RES = (
    re.compile(
        r"(?:filings?|reports?|10-?k|10-?q|8-?k|proxy(?:\s+statement)?)\s+(?:for|of|from|by|on|about)\s+(?P<c>.+)$",
    ),
    re.compile(r"^(?:what|anything)\s+(?:did|has|have)\s+(?P<c>.+?)\s+(?:file|filed|submit(?:ted)?)\b"),
    re.compile(r"^(?:has|did|have)\s+(?P<c>.+?)\s+(?:file|filed)\b"),
    re.compile(
        r"^(?P<c>[a-z0-9&.'-]+(?:\s+[a-z0-9&.'-]+){0,2}?)(?:'s|s')?\s+(?:latest\s+|recent\s+|newest\s+|last\s+|new\s+)?"
        r"(?:sec\s+)?(?:filings?|10-?k|10-?q|8-?k|annual\s+report|quarterly\s+report)\b",
    ),
    re.compile(r"\b(?:sec|edgar)\s+(?:filings?\s+)?(?:for|of|on|about|from)?\s*(?P<c>.+)$"),
)
COMPANY_TRIM_RE = re.compile(
    r"^(?:the\s+)|(?:\s+(?:recently|lately|latest|recent|this\s+year|last\s+year|with\s+the\s+sec|on\s+edgar|"
    r"to\s+the\s+sec|anything(?:\s+new)?|lately))+$",
)
NOT_A_COMPANY = {"me", "you", "my", "i", "we", "it", "the", "a", "sec", "edgar", "company", "any", "anything", "they"}
QUESTION_WORDS = {"what", "what's", "whats", "who", "how", "which", "where", "when", "why", "is", "are", "do", "does",
                  "can", "should", "my", "your", "our", "their", "this", "that", "organize", "file", "i'm", "im"}
PERSONA_LIST_RE = re.compile(
    r"^(?:list|show|which|what)\s+(?:me\s+)?(?:the\s+)?(?:personas|buddies|personalities)\b"
    r"|^(?:what|which)\s+(?:personas|buddies)\b|^who\s+(?:else\s+)?can\s+you\s+be\b",
)
PERSONA_EXPLICIT_RE = re.compile(
    r"^(?:(?:switch|change|set|swap|pick|use)\s+)?(?:the\s+|my\s+|your\s+)?(?:persona|buddy|personality|character)s?"
    r"(?:\s+(?:to|as))?(?:\s+(?P<name>.*))?$",
)
PERSONA_VERB_RE = re.compile(
    r"^(?:(?:switch|change|swap|go|turn)\s+(?:back\s+)?(?:in)?to|be|become|talk\s+like|act\s+like|use|bring\s+(?:back|out))"
    r"\s+(?P<name>.+)$",
)
PERSONA_NAME_TRIM_RE = re.compile(r"\s+(?:mode|persona|again|instead|please|now|back)$|^(?:the|a)\s+")
FLIGHT_REWRITE_RE = re.compile(r"\b(?:fly|flight|plane\s+tickets?|airfare)\b")
SUMMARY_RES = (
    re.compile(r"^what\s+did\s+(?P<name>[a-z][\w.'-]*(?:\s+[a-z][\w.'-]*){0,2})\s+(?:text|message)(?:ed)?\s+me\b"),
    re.compile(r"^what\s+did\s+(?P<name>[a-z][\w.'-]*(?:\s+[a-z][\w.'-]*){0,2})\s+say$"),
    re.compile(r"^(?:texts|messages|imessages)\s+(?:from|with)\s+(?P<name>.+)$"),
    re.compile(r"^(?:recap|catch\s+me\s+up\s+on)\s+(?:my\s+)?(?:chat|texts|messages|conversation)\s+with\s+(?P<name>.+)$"),
)
NOT_A_NAME = {"me", "my", "myself", "you", "it", "they", "everyone", "anyone"}
CATCH_UP_RE = re.compile(r"^(?:any|got\s+any)\s+(?:new\s+)?(?:texts|messages|imessages)\b|^(?:new|unread)\s+texts\b")
SCREEN_RE = re.compile(
    r"\b(?:look|glance|read|see|check|describe|scan|peek)\b.*\bscreen\b|\bwhat(?:'s|s|\s+is)\s+on\s+(?:my|the|this)\s+screen\b"
    r"|\bwhat\s+am\s+i\s+(?:looking\s+at|seeing|working\s+on)\b",
)
MAIL_SEND_RE = re.compile(
    r"^(?:send|compose|draft|forward)\s+(?:an?\s+|the\s+|this\s+|that\s+)?(?:e-?mail|mail|reply)\b"
    r"|^(?:reply|respond)\s+to\s+(?:the\s+|this\s+|that\s+|his\s+|her\s+|their\s+|an?\s+)?(?:e-?mail|mail)\b"
    r"|^e-?mail\s+\w+(?:\s+\w+)?\s+(?:that|about|saying|and\s+(?:say|tell))\b"
    r"|^write\s+(?:an?\s+)?e-?mail\s+to\b",
)
INBOX_RES = (
    re.compile(r"\b(?:inbox|mailbox)\b"),
    re.compile(
        r"^(?:open|check|show|read|see|view|go\s+to|look\s+at|any|get|pull\s+up|bring\s+up)\s+(?:me\s+)?(?:my\s+)?"
        r"(?:new\s+|unread\s+|latest\s+|recent\s+)?(?:e-?mails?|mail)\b",
    ),
    re.compile(r"^(?:do\s+i\s+have|have\s+i\s+got|did\s+i\s+get|got)\s+(?:any\s+)?(?:new\s+|unread\s+)?(?:e-?mails?|mail)\b"),
    re.compile(r"^(?:unread|new|recent|latest)?\s*(?:e-?mails?|mail)(?:\s+(?:from|about)\b.*)?$"),
    re.compile(r"^search\s+(?:my\s+)?(?:e-?mails?|mail|inbox)\b"),
)
INBOX_FROM_RE = re.compile(r"\b(?:e-?mails?|mail|messages?)\s+(?:from|by)\s+(?P<s>[\w.@'-]+)")
INBOX_ABOUT_RE = re.compile(r"\b(?:e-?mails?|mail)\s+(?:about|regarding|re|mentioning)\s+(?P<q>.+)$")
INBOX_SEARCH_RE = re.compile(r"^search\s+(?:my\s+)?(?:e-?mails?|mail|inbox)\s+(?:for\s+)?(?P<q>.+)$")
CALENDAR_RE = re.compile(
    r"\b(?:calendar|agenda|schedule)\b|\b(?:meetings?|events?|appointments?)\b.*\b(?:today|tomorrow|tonight|this\s+week)\b"
    r"|^(?:what(?:'s|s|\s+is)|what\s+do\s+i\s+have|anything)\s+(?:on\s+|planned\s+|happening\s+)?(?:for\s+)?"
    r"(?:today|tomorrow|tonight|this\s+(?:afternoon|evening|morning))\b"
    r"|\bam\s+i\s+(?:free|busy)\b|\bnext\s+(?:meeting|event|appointment)\b|\bwhen\s+is\s+my\s+next\b",
)
VOICE_RES = (
    (re.compile(r"^voice(?:\s+(?:replies|output))?(?:\s+(?P<s>\w+))?$"), None),
    (re.compile(r"^(?:turn|switch|set)\s+(?P<s>on|off)\s+(?:the\s+|your\s+)?voice(?:\s+replies)?$"), None),
    (re.compile(r"^(?:turn|switch|set)\s+(?:the\s+|your\s+)?voice(?:\s+replies)?\s+(?P<s>on|off)$"), None),
    (re.compile(r"^(?:talk|speak|reply|answer)\s+(?:to\s+me\s+)?(?:out\s+loud|aloud)\b|^(?:read|say)\s+(?:your\s+)?(?:replies|answers)\s+(?:out\s+loud|aloud)$"), "on"),
    (re.compile(r"^(?:stop\s+talking|be\s+quiet|mute(?:\s+yourself)?|shut\s+up|no\s+more\s+voice|stop\s+speaking)$"), "off"),
)
LISTEN_RE = re.compile(r"^(?:listen(?:\s+to\s+me)?|start\s+listening|dictate|let\s+me\s+(?:talk|speak)|use\s+the\s+mic(?:rophone)?)$")
HELP_RE = re.compile(
    r"^(?:help|commands|features|what\s+can\s+(?:you|twin)\s+do|what\s+are\s+your\s+(?:features|skills|commands)"
    r"|how\s+do\s+i\s+use\s+(?:you|twin)|what\s+do\s+you\s+do)$",
)
HIDE_RE = re.compile(r"^(?:hide|go\s+away|disappear|vanish|dismiss|close)(?:\s+(?:yourself|the\s+window|twin|now|for\s+now))?$")
INGEST_RE = re.compile(
    r"^(?:ingest|read|load|open|import|add)\s+(?:this\s+|the\s+|my\s+|a\s+)?(?:document|doc|file|pdf)?\s*(?:at\s+)?(?P<p>[~/]\S.*)$",
    re.I,
)
INGEST_CUE_RE = re.compile(r"^(?:ingest|load|import|read|add)\s+(?:this\s+|the\s+|my\s+|a\s+)?(?:document|doc|file|pdf)\b|^ingest$")
FORGET_RE = re.compile(
    r"^forget$|^(?:forget|unload|drop|clear|close|remove)\s+(?:the\s+|that\s+|this\s+|my\s+)?(?:document|doc|file|pdf)\b",
)
SETUP_EDGAR_RE = re.compile(r"^(?:setup|set\s+up)\s+edgar$|^(?:set|change|add)\s+(?:my\s+)?(?:sec|edgar)\s+(?:contact|email)\b")
SETUP_RE = re.compile(
    r"^(?:open\s+)?(?:settings|setup|set\s+up|preferences)$"
    r"|^(?:change|switch|set)\s+(?:the\s+|my\s+|your\s+)?(?:ai\s+)?(?:provider|model|api\s+key)\b"
    r"|^(?:switch|change|move)\s+to\s+(?:anthropic|openai|gemini|ollama|xai|claude|gpt|grok)\b",
)
SLASH_WORD_RE = re.compile(r"^/(\S+)")
MAIL_WORD = r"(?:e-?mails?|mail|messages?)"
IMPORTANT_MAIL_RE = re.compile(
    rf"\b(?:most\s+)?important\s+{MAIL_WORD}\b|\b(?:priority|urgent)\s+{MAIL_WORD}\b"
    r"|\bwhat(?:'s|s|\s+is)\s+(?:most\s+)?important\s+in\s+my\s+(?:inbox|e-?mail|mail)\b"
    r"|\bwhat\s+matters\s+in\s+my\s+(?:inbox|e-?mail|mail)\b|\b(?:inbox|e-?mail|mail)\s+(?:highlights|priorities)\b"
    r"|\bmost\s+important\s+(?:in\s+my\s+)?(?:inbox|e-?mail|mail)\b|\bwhat\s+should\s+i\s+(?:read|answer)\s+first\b",
)
MISSED_MAIL_RE = re.compile(
    r"\b(?:spam|junk|trash|bin)\b.*\b(?:important|anything|missed|miss|buried|real)\b"
    r"|\b(?:important|anything|missed|buried)\b.*\b(?:spam|junk|trash)\b|^did\s+i\s+miss\s+anything$"
    rf"|\bmissed\s+(?:any\s+)?{MAIL_WORD}\b|\bburied\s+{MAIL_WORD}\b|\b(?:e-?mails?|mail)\s+i\s+(?:might\s+have\s+)?missed\b",
)
THIS_MAIL = r"(?:this|that|the|my\s+open)\s+(?:e-?mail|mail|message)"
EMAIL_HELP_RES = (
    ("summary", re.compile(
        rf"^(?:summari[sz]e|sum\s+up|tl;?dr|recap|give\s+me\s+(?:a\s+)?summary\s+of)\s+{THIS_MAIL}\b"
        rf"|^what(?:'s|s|\s+is)\s+{THIS_MAIL}\s+about\b|^summari[sz]e\s+(?:it|this)$",
    )),
    ("actions", re.compile(
        rf"\b(?:what\s+do\s+i\s+(?:need|have)\s+to\s+do|action\s+items?|to-?dos?|next\s+steps)\b.*\b{THIS_MAIL}\b"
        r"|^(?:action\s+items|what\s+do\s+i\s+need\s+to\s+do\s+here)$",
    )),
    ("facts", re.compile(
        rf"\b(?:key\s+(?:facts|details|points)|important\s+details|main\s+points)\b.*\b{THIS_MAIL}\b"
        r"|^key\s+(?:facts|details)$",
    )),
)
EMAIL_KINDS = {"summary", "actions", "facts"}
AVATAR_WORDS = {
    "flame": ("fire", "fiery", "flame", "hype", "spark", "energetic", "excited"),
    "cloud": ("cloud", "sleepy", "calm", "chill", "gentle", "soft", "relaxed", "quiet"),
    "ghost": ("ghost", "spooky", "sly", "teasing", "mischievous", "shadow", "sneaky"),
    "monogram": ("plain", "neutral", "boring", "serious", "professional", "normal"),
    "bun": ("default", "original", "cheerful", "regular", "bun"),
}
PERSONA_DESCRIBED_RE = re.compile(r"^(?:the|a|an)\s|\b(?:one|persona|buddy|mode|personality|version)\b")
DESCRIPTOR_STOP = {"personality", "answers", "little", "never", "full", "rush", "with", "from", "your", "that"}
MODEL_GUARDS = {
    "email_help": re.compile(r"\b(?:e-?mail|mail|message|this|it|gist|summary|summari[sz]e|facts|details|do)\b"),
    "missed_mail": re.compile(r"\b(?:spam|junk|trash|bin|miss(?:ed)?|buried|archive)\b"),
    "important_mail": re.compile(r"\b(?:e-?mails?|mail|inbox|messages?)\b"),
    "help": re.compile(r"\b(?:help|commands?|features?|abilities|able\s+to|can\s+you\s+do|what\s+do\s+you\s+do|skills?)\b"),
    "screen": re.compile(r"\b(?:screen|window|looking\s+at|seeing|this\s+(?:page|app|tab|site|doc))\b"),
    "catch_up": re.compile(r"\b(?:miss(?:ed)?|catch|texts?|messages?|today|fill\s+me\s+in|up\s+to\s+speed)\b"),
    "listen": re.compile(r"\b(?:listen|mic(?:rophone)?|talk|speak|say|dictate)\b"),
    "hide": re.compile(r"\b(?:hide|away|close|disappear|vanish|leave|minimi[sz]e)\b"),
    "forget": re.compile(r"\b(?:forget|document|file|pdf|unload)\b"),
    "setup": re.compile(r"\b(?:settings?|setup|set\s+up|provider|model|api\s+key|ollama|openai|anthropic|gemini)\b"),
}


def structured_json(client, system, text, schema, tokens, send=None):
    try:
        if client is not None and llm_providers.PROVIDERS.get(client.provider, {}).get("local"):
            body = {
                "model": client.model,
                "messages": [{"role": "system", "content": system}, {"role": "user", "content": text}],
                "stream": False,
                "format": schema,
                "options": {"temperature": 0, "num_predict": tokens},
            }
            data = llm_providers.post_json(OLLAMA_CHAT_URL, "", body, CLASSIFY_TIMEOUT)
            content = (data.get("message") or {}).get("content") or ""
        elif send is not None:
            content = send(system, text)
        else:
            return None
    except llm_providers.ProviderError:
        return None
    match = re.search(r"\{.*\}", content or "", re.S)
    if not match:
        return None
    try:
        return json.loads(match.group(0))
    except ValueError:
        return None


class Route:
    def __init__(self, intent, args=None, problem=None, value="", source="rule"):
        self.intent = intent
        self.args = args or {}
        self.problem = problem
        self.value = value
        self.source = source

    def __repr__(self):
        return f"Route({self.intent!r}, {self.args!r}, problem={self.problem!r}, source={self.source!r})"


class Intent:
    def __init__(self, name, handler, aliases, example, summary, parse, from_value):
        self.name = name
        self.handler = handler
        self.aliases = aliases
        self.example = example
        self.summary = summary
        self.parse = parse
        self.from_value = from_value


def normalize(text):
    raw = text.replace("’", "'").strip()
    slash = raw.startswith("/")
    text = raw.lstrip("/").strip()
    text = FILLER_RE.sub("", text, count=1)
    text = text.strip(" .!?,").lower()
    text = TRAILING_RE.sub("", text).strip(" .!?,")
    return text, slash


def correct_keywords(text):
    words = []
    for word in text.split(" "):
        if len(word) >= 5 and word not in KEYWORDS:
            match = difflib.get_close_matches(word, KEYWORDS, n=1, cutoff=0.84)
            word = match[0] if match else word
        words.append(word)
    return " ".join(words)


def contains_phrase(text, value):
    value = value.lower().strip()
    return bool(value) and value in text.lower()


class Router:
    def __init__(self, personas, is_catch_up, contact_name, is_screen_question, persona_words=None):
        self.personas = personas
        self.persona_words = {
            key: {word for word in words if len(word) >= 4 and word not in DESCRIPTOR_STOP}
            for key, words in (persona_words or {}).items()
        }
        self.is_catch_up = is_catch_up
        self.contact_name = contact_name
        self.is_screen_question = is_screen_question
        self.persona_lookup = {}
        for key, name in personas.items():
            self.persona_lookup[key.lower()] = key
            self.persona_lookup[name.lower()] = key
        self.intents = self.build()
        self.by_name = {intent.name: intent for intent in self.intents}

    def match_persona(self, value, descriptors=True):
        value = PERSONA_NAME_TRIM_RE.sub("", value.strip().lower()).strip(" .!?,'\"")
        value = PERSONA_NAME_TRIM_RE.sub("", value).strip()
        if not value:
            return None
        if value in self.persona_lookup:
            return self.persona_lookup[value]
        match = difflib.get_close_matches(value, list(self.persona_lookup), n=1, cutoff=0.72)
        if match:
            return self.persona_lookup[match[0]]
        return self.persona_from_words(value) if descriptors else None

    def persona_from_words(self, text):
        words = set(re.findall(r"[a-z]+", text.lower()))
        named = {self.persona_lookup[word] for word in words if word in self.persona_lookup}
        if len(named) == 1:
            return named.pop()
        hits = {key for key, descriptors in self.persona_words.items() if words & descriptors}
        return hits.pop() if len(hits) == 1 else None

    def parse_persona(self, text, raw):
        if PERSONA_LIST_RE.search(text):
            return {}
        explicit = PERSONA_EXPLICIT_RE.match(text)
        if explicit:
            name = (explicit.group("name") or "").strip()
            if not name:
                return {}
            key = self.match_persona(name)
            return {"persona": key} if key else Route("persona", problem="unknown_persona", value=name)
        verb = PERSONA_VERB_RE.match(text)
        if verb:
            target = verb.group("name")
            described = bool(PERSONA_DESCRIBED_RE.search(target))
            key = self.match_persona(target, descriptors=described)
            if key:
                return {"persona": key}
        return None

    def persona_from_value(self, value, text):
        key = self.match_persona(value) if contains_phrase(text, value) else None
        key = key or self.persona_from_words(text)
        return {"persona": key} if key else {}

    def parse_sec(self, text, raw):
        stripped = LEAD_VERB_RE.sub("", text, count=1)
        parsed = research_search.parse_filing_query(stripped)
        if parsed and parsed["company_text"].lower() not in NOT_A_COMPANY:
            return {"company": parsed["company_text"], "form": parsed["form_type"]}
        if not SEC_CUE_RE.search(stripped) and not SEC_COMPANY_RES[1].search(stripped):
            return None
        form_match = FORM_RE.search(stripped)
        form = research_search._canon_form(form_match.group(1)) if form_match else None
        for pattern in SEC_COMPANY_RES:
            match = pattern.search(stripped)
            if not match:
                continue
            company = self.clean_company(match.group("c"))
            if company:
                return {"company": company, "form": form or DEFAULT_FORM}
        if SEC_STRONG_RE.search(stripped):
            return Route("sec_filing", problem="missing_company")
        return None

    def clean_company(self, company):
        company = re.sub(r"\s+", " ", company).strip(" .,!?'\"")
        previous = None
        while previous != company:
            previous = company
            company = COMPANY_TRIM_RE.sub("", company).strip(" .,!?'\"")
            company = re.sub(r"(?:'s|s')$", "", company).strip()
        if not company or company in NOT_A_COMPANY or len(company.split()) > 4:
            return None
        if company.split()[0] in QUESTION_WORDS:
            return None
        return company

    def sec_from_value(self, value, text):
        company = self.clean_company(value.lower())
        if not company or not contains_phrase(text, company):
            return None
        form_match = FORM_RE.search(text)
        form = research_search._canon_form(form_match.group(1)) if form_match else None
        return {"company": company, "form": form or DEFAULT_FORM}

    def parse_flights(self, text, raw):
        query = travel_search.parse_flight_query(text)
        if query is None and FLIGHT_REWRITE_RE.search(text):
            query = travel_search.parse_flight_query(FLIGHT_REWRITE_RE.sub("flights", text))
        return {"query": query} if query else None

    def flights_from_value(self, value, text):
        parsed = self.parse_flights(text, text)
        if parsed:
            return parsed
        city = value.strip(" .,!?").lower()
        if not city or not contains_phrase(text, city) or len(city.split()) > 3:
            return None
        date_match = travel_search.DATE_PHRASE_RE.search(text)
        return {"query": {"origin_text": None, "destination_text": city,
                          "date_phrase": date_match.group(1).lower() if date_match else None}}

    def parse_summary(self, text, raw):
        name = self.contact_name(raw) or self.contact_name(text)
        if not name:
            for pattern in SUMMARY_RES:
                match = pattern.match(text)
                if match:
                    name = match.group("name").strip(" .,!?")
                    break
        if not name or name.lower() in NOT_A_NAME:
            return None
        return {"name": name}

    def summary_from_value(self, value, text):
        value = value.strip(" .,!?")
        if not value or value.lower() in NOT_A_NAME or not contains_phrase(text, value):
            return None
        return {"name": value}

    def parse_catch_up(self, text, raw):
        return {} if self.is_catch_up(raw) or CATCH_UP_RE.search(text) else None

    def parse_screen(self, text, raw):
        return {} if self.is_screen_question(raw) or SCREEN_RE.search(text) else None

    def parse_mail_send(self, text, raw):
        return Route("mail_send", problem="mail_send") if MAIL_SEND_RE.search(text) else None

    def parse_inbox(self, text, raw):
        if not any(pattern.search(text) for pattern in INBOX_RES):
            return None
        args = {"unread": bool(re.search(r"\b(?:unread|new)\b", text)), "query": ""}
        search = INBOX_SEARCH_RE.match(text)
        about = INBOX_ABOUT_RE.search(text)
        sender = INBOX_FROM_RE.search(text)
        if search:
            args["query"] = search.group("q").strip()
        elif about:
            args["query"] = about.group("q").strip()
        elif sender:
            args["query"] = "from:" + sender.group("s").strip()
        return args

    def inbox_from_value(self, value, text):
        value = value.strip()
        query = value if value and contains_phrase(text, value) and value.lower() not in ("inbox", "mail", "email") else ""
        return {"unread": bool(re.search(r"\b(?:unread|new)\b", text)), "query": query}

    def parse_important_mail(self, text, raw):
        return {} if IMPORTANT_MAIL_RE.search(text) else None

    def parse_missed_mail(self, text, raw):
        return {} if MISSED_MAIL_RE.search(text) else None

    def parse_email_help(self, text, raw):
        for kind, pattern in EMAIL_HELP_RES:
            if pattern.search(text):
                return {"kind": kind}
        return None

    def email_help_from_value(self, value, text):
        value = value.strip().lower()
        if value in EMAIL_KINDS:
            return {"kind": value}
        if re.search(r"\b(?:do|action|todo|to-do|next)\b", text):
            return {"kind": "actions"}
        if re.search(r"\b(?:facts|details|points)\b", text):
            return {"kind": "facts"}
        return {"kind": "summary"}

    def parse_calendar(self, text, raw):
        return {} if CALENDAR_RE.search(text) else None

    def parse_voice(self, text, raw):
        for pattern, state in VOICE_RES:
            match = pattern.match(text)
            if match:
                found = state or (match.groupdict().get("s") or "")
                return {"state": found}
        return None

    def voice_from_value(self, value, text):
        value = value.strip().lower()
        return {"state": value if value in ("on", "off") else ""}

    def parse_listen(self, text, raw):
        return {} if LISTEN_RE.match(text) else None

    def parse_help(self, text, raw):
        return {} if HELP_RE.match(text) else None

    def parse_hide(self, text, raw):
        return {} if HIDE_RE.match(text) else None

    def parse_ingest(self, text, raw):
        match = INGEST_RE.match(raw.lstrip("/").strip()) or INGEST_RE.match(text)
        if match:
            return {"path": match.group("p").strip()}
        if INGEST_CUE_RE.search(text):
            return Route("ingest", problem="missing_path")
        return None

    def ingest_from_value(self, value, text):
        paths = re.findall(r"(?:^|\s)([~/]\S+)", text)
        return {"path": paths[0]} if paths else Route("ingest", problem="missing_path")

    def parse_forget(self, text, raw):
        return {} if FORGET_RE.match(text) else None

    def parse_setup(self, text, raw):
        if SETUP_EDGAR_RE.match(text):
            return {"target": "edgar"}
        return {"target": ""} if SETUP_RE.match(text) else None

    def parse_redact(self, text, raw):
        return {} if raw.startswith("/redact-test") else None

    def build(self):
        names = ", ".join(self.personas.values())
        empty = lambda value, text: {}
        never = lambda value, text: None
        return [
            Intent("redact_test", "do_redact_test", ["/redact-test"], "", "", self.parse_redact, never),
            Intent("persona", "do_persona", ["persona", "switch to", "be", "become", "talk like"],
                   "can you be luna -> luna", f"switch personality ({names})", self.parse_persona,
                   self.persona_from_value),
            Intent("voice", "do_voice", ["voice", "talk out loud", "stop talking", "mute"],
                   "read your answers out loud -> on", "turn spoken replies on or off", self.parse_voice,
                   self.voice_from_value),
            Intent("listen", "do_listen", ["listen", "dictate", "mic"], "let me say it out loud ->",
                   "listen to the microphone so the user can talk instead of type", self.parse_listen, empty),
            Intent("help", "do_help", ["help", "what can you do", "commands"], "what are you able to do ->",
                   "explain what Twin can do", self.parse_help, empty),
            Intent("hide", "do_hide", ["hide", "go away", "close"], "get out of my way ->",
                   "hide the Twin window", self.parse_hide, empty),
            Intent("ingest", "do_ingest", ["ingest", "read document", "load file"],
                   "read the pdf at ~/Downloads/lease.pdf -> ~/Downloads/lease.pdf",
                   "read a local document (PDF or image) so the user can ask about it", self.parse_ingest,
                   self.ingest_from_value),
            Intent("forget", "do_forget", ["forget", "unload document"], "stop using that file ->",
                   "forget the document that was loaded", self.parse_forget, empty),
            Intent("mail_send", "do_mail_send", ["send email", "reply to email", "draft email"],
                   "email my landlord that rent is late ->", "", self.parse_mail_send,
                   lambda value, text: Route("mail_send", problem="mail_send")),
            Intent("email_help", "do_email_help", ["summarize this email", "action items", "key facts"],
                   "give me the gist of this email -> summary",
                   "summarize the open email, list its action items, or pull out its key facts",
                   self.parse_email_help, self.email_help_from_value),
            Intent("missed_mail", "do_missed_mail", ["anything in spam", "did i miss anything", "buried mail"],
                   "was anything real caught in my junk folder ->",
                   "find important mail that ended up in Trash, Junk or the archive instead of the inbox",
                   self.parse_missed_mail, empty),
            Intent("important_mail", "do_important_mail", ["most important mail", "priority email"],
                   "which emails should i deal with first ->",
                   "show the ten most important emails in the inbox with a short reason for each",
                   self.parse_important_mail, empty),
            Intent("inbox", "do_inbox", ["inbox", "email", "mail", "unread"], "anything new from my bank -> bank",
                   "open the user's Mail inbox in this window, with an unread filter and search",
                   self.parse_inbox, self.inbox_from_value),
            Intent("sec_filing", "do_sec_filing", ["sec", "filings", "10-k", "10-q", "8-k", "edgar"],
                   "how is nvidia doing according to its reports -> nvidia",
                   "look up a public company's latest SEC filing and summarize it",
                   self.parse_sec, self.sec_from_value),
            Intent("flights", "do_flights", ["flights", "fly to"], "get me to denver next friday -> denver",
                   "search real flights to a city", self.parse_flights, self.flights_from_value),
            Intent("message_summary", "do_message_summary", ["summarize messages with", "what did x text me"],
                   "recap my chat with sam -> sam", "summarize the user's Messages conversation with one contact",
                   self.parse_summary, self.summary_from_value),
            Intent("catch_up", "do_catch_up", ["catch me up", "what did i miss"], "fill me in on today ->",
                   "catch the user up on today's texts as a quick digest", self.parse_catch_up, empty),
            Intent("screen", "do_screen", ["screen", "what am i looking at"], "what's this window about ->",
                   "take one look at the screen when asked and describe it", self.parse_screen, empty),
            Intent("calendar", "do_calendar", ["calendar", "schedule", "agenda", "meetings"],
                   "do i have anything later ->", "answer questions about today's calendar",
                   self.parse_calendar, empty),
            Intent("setup", "do_setup", ["settings", "setup", "change provider"], "use a different ai model ->",
                   "open settings to change the AI provider or model", self.parse_setup,
                   lambda value, text: {"target": ""}),
        ]

    def route(self, text):
        normalized, slash = normalize(text)
        if not normalized:
            return None
        raw = text.replace("’", "'").strip()
        corrected = correct_keywords(normalized)
        for candidate in dict.fromkeys((normalized, corrected)):
            for intent in self.intents:
                result = intent.parse(candidate, raw)
                if result is None:
                    continue
                return result if isinstance(result, Route) else Route(intent.name, result)
        if slash:
            word = SLASH_WORD_RE.match(raw)
            return Route("unknown_command", problem="unknown_command", value=word.group(1) if word else raw)
        return None

    def classifier_prompt(self):
        lines = [
            "Pick the intent of the user's message for a Mac assistant app. Use chat for questions, facts and"
            " small talk. Reply with JSON only:",
            '{"intent": "<name>", "value": "<short text from the message or empty>"}',
            "Intents:",
        ]
        for intent in self.intents:
            if intent.example:
                example, _, value = intent.example.partition(" -> ")
                lines.append(f'- {intent.name}: "{example}" -> value "{value.strip()}"')
        lines.append('- chat: anything else, like "tell me a joke" -> value ""')
        return "\n".join(lines)

    def classifier_schema(self):
        names = [intent.name for intent in self.intents if intent.example] + ["chat"]
        return {
            "type": "object",
            "properties": {"intent": {"type": "string", "enum": names}, "value": {"type": "string"}},
            "required": ["intent", "value"],
        }

    def validate(self, data, text):
        if not isinstance(data, dict):
            return Route("chat", source="model")
        name, value = data.get("intent"), data.get("value", "")
        if not isinstance(name, str) or not isinstance(value, str):
            return Route("chat", source="model")
        intent = self.by_name.get(name)
        if intent is None or not intent.example:
            return Route("chat", source="model")
        normalized, _ = normalize(text)
        guard = MODEL_GUARDS.get(name)
        if guard is not None and not guard.search(normalized):
            return Route("chat", source="model")
        result = intent.from_value(value, normalized)
        if result is None:
            return Route("chat", source="model")
        if isinstance(result, Route):
            result.source = "model"
            return result
        return Route(name, result, source="model")

    def classify(self, text, client, send=None):
        data = structured_json(client, self.classifier_prompt(), text, self.classifier_schema(), CLASSIFY_TOKENS, send)
        return self.validate(data, text) if data is not None else Route("chat", source="model")

    def capabilities_text(self):
        features = "; ".join(intent.summary for intent in self.intents if intent.summary)
        return (
            "Twin, the app you live in, can also do these things when the user asks for them in their own words: "
            f"{features}. If the user asks about one of these, don't say you can't. Tell them to just ask for it "
            "in their own words. Twin can't send email or spend money for the user."
        )
