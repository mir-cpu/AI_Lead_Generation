"""Bounded local copy generation. Only recognized service categories leave Flask."""
import http.client
import json
import os
import re
import threading
import time
from collections import deque

MODEL = "llama2:7b"
VERSION = "roof-v1"
LOCK = threading.Lock()
REQUESTS = deque()
CATEGORIES = {
    "repair": "Describe the damage, when you noticed it and where it appears.",
    "replacement": "Share the age of your roof and what you want to change.",
    "inspection": "Tell us which areas concern you and why you want them checked.",
    "installation": "Include the building type and your preferred roofing material.",
    "maintenance": "Tell us about visible wear and your maintenance goals.",
    "leak": "Describe where you see water and when it first appeared.",
    "gutter": "Tell us where water collects or spills over.",
}
LIMITS = {"headline":80, "subheadline":155, "cta":36, "seo":150}
SCHEMA = {"type":"object","properties":{k:{"type":"string"} for k in LIMITS},
          "required":list(LIMITS),"additionalProperties":False}
SCHEMA["properties"]["cta"] = {"type":"string","enum":["Request a Quote","Get a Roofing Quote","Ask for a Quote"]}
# Reject factual marketing claims, contact information, markup and pricing.
BLOCK = re.compile(r"\b(?:free|best|guarante\w*|warrant\w*|licen[cs]\w*|certif\w*|insur\w*|"
                   r"award\w*|trusted|rated|expert\w*|affordable|discount\w*|same.day|fast\w*|"
                   r"emergency|years?|decades?|today|immediate\w*|price\w*|call|visit|www|"
                   r"premium|quality|leading|experienced|reliable|professional\w*|specialist\w*)\b",re.I)


def build_prompt(categories, tone):
    prompt = (
        "Write short English website copy for homeowners requesting a roofing quote. "
        f"Voice: {tone}. Topics: {', '.join(categories)}. "
        "JSON only. headline: short homeowner question about a roof. "
        "subheadline: ask for project details. cta: two to four words asking for a quote. "
        "seo: one short project description. Only use letters and normal punctuation. "
        "No company names, locations, promises, superlatives, credentials, prices, time or numbers."
    )
    return prompt


def hosted_enabled():
    return os.getenv("KHADIJA_HOSTED_AI") == "1" and bool(os.getenv("OPENAI_API_KEY"))


def hosted_copy(categories, tone):
    if not hosted_enabled():
        raise ValueError("disabled")
    payload = dict(model="gpt-4o-mini",store=False,max_completion_tokens=220,
                   messages=[dict(role="user",content=build_prompt(categories,tone))],
                   response_format=dict(type="json_schema",json_schema=dict(
                       name="roofing_copy",strict=True,schema=SCHEMA)))
    conn=http.client.HTTPSConnection("api.openai.com",timeout=12)
    try:
        conn.request("POST","/v1/chat/completions",json.dumps(payload),{
            "Authorization":"Bearer "+os.environ["OPENAI_API_KEY"],"Content-Type":"application/json"})
        response=conn.getresponse()
        if response.status!=200:
            raise ValueError("unavailable")
        result=json.loads(response.read(65536))
        choice=result["choices"][0]
        if choice["finish_reason"]!="stop":
            raise ValueError("incomplete")
        return dict(response=choice["message"]["content"],eval_count=result["usage"]["total_tokens"])
    finally:
        conn.close()


def local_copy(categories, tone):
    prompt=build_prompt(categories,tone)
    data = dict(model=MODEL, prompt=prompt, stream=False, format=SCHEMA, keep_alive=0,
                options=dict(num_ctx=1024,num_predict=160,temperature=0.35,seed=42))
    port = int(os.environ.get("KHADIJA_OLLAMA_PORT","11434"))
    conn = http.client.HTTPConnection("127.0.0.1",port,timeout=90)
    try:
        conn.request("POST","/api/generate",json.dumps(data),{"Content-Type":"application/json"})
        response = conn.getresponse()
        if response.status != 200:
            raise ValueError("unavailable")
        result = json.loads(response.read(65536))
        if not isinstance(result,dict) or result.get("done") is not True:
            raise ValueError("incomplete")
        return result
    finally:
        conn.close()


def generate(content, mode, tone):
    services = content["services"]
    categories = []
    for service in services:
        category = next((k for k in CATEGORIES if k in service["name"].lower()),"roofing")
        if category not in categories:
            categories.append(category)
        service["description"] = CATEGORIES.get(category,"Describe your roofing project and any concerns.")
    content["faq"] = [
        {"question":"What should I include in my request?",
         "answer":"Choose a service, enter the project ZIP code and describe what you have noticed."},
        {"question":"Does submitting a request book an appointment?",
         "answer":"No. Your request is saved for review. Scheduling is a separate step."}]
    meta = dict(method="template",prompt=VERSION,model=None,tone=tone,tokens=0)
    content["generation"] = meta
    if mode == "template":
        return meta
    hosted = mode == "hosted_ai"
    meta.update(model="gpt-4o-mini" if hosted else MODEL,method="fallback",reason="AI model busy. Template saved.")
    if not LOCK.acquire(blocking=False):
        return meta
    try:
        now = time.monotonic()
        while REQUESTS and REQUESTS[0] <= now-60:
            REQUESTS.popleft()
        if len(REQUESTS)>=5:
            meta["reason"]="AI request limit reached. Template saved."
            return meta
        REQUESTS.append(now)
        meta["reason"]="AI model unavailable. Template saved."
        result = (hosted_copy if hosted else local_copy)(categories,tone)
        meta["reason"]="AI copy did not pass checks. Template saved."
        meta["tokens"]=int(result.get("eval_count",0))+int(result.get("prompt_eval_count",0))
        copy = json.loads(result["response"])
        if not isinstance(copy,dict) or copy.keys()!=LIMITS.keys():
            return meta
        replaced=[]
        defaults={"seo":content["seo"]["description"],"subheadline":content["hero"]["subheadline"],
                  "cta":content["hero"]["cta_text"]}
        for key,limit in LIMITS.items():
            value=copy[key]
            if (not isinstance(value,str) or not 4<=len(value.strip())<=limit
                    or not re.fullmatch(r"[A-Za-z ,.!?\u2019'&-]+",value) or BLOCK.search(value)
                    or (key=="cta" and value not in SCHEMA["properties"]["cta"]["enum"])):
                if key=="headline":
                    return meta
                replaced.append(key)
                copy[key]=defaults[key]
        if "roof" not in copy["headline"].lower() or "?" not in copy["headline"]:
            return meta
        meta["template_fields"]=replaced
        content["hero"].update(headline=copy["headline"],subheadline=copy["subheadline"],cta_text=copy["cta"])
        content["seo"].update(title=content["company"]["name"]+" | "+copy["headline"],description=copy["seo"])
        meta.update(method=mode)
        meta.pop("reason")
    except (IndexError,ValueError,TypeError,KeyError,OSError,http.client.HTTPException,OverflowError,RecursionError):
        pass
    finally:
        LOCK.release()
    return meta
