"""Rama — fraud/spam/link risk analysis (text heuristics).

User koi message/link paste kare to risk check: phishing words, OTP/password
maangna, lottery/prize, suspicious links (shortener, IP URL, lookalike
brand, ajeeb TLD), urgency pressure, crypto-doubling type scam patterns.

IMAANDARI: ye sirf TEXT ka analysis hai — phone/device ka full scan nahi
hai, aur koi antivirus nahi hai. Result me ye saaf likha aata hai.
"""
import re
import urllib.parse

_URL_RE = re.compile(r"https?://[^\s<>()\"']+|www\.[^\s<>()\"']+", re.I)

_SHORTENERS = {
    "bit.ly", "tinyurl.com", "t.co", "goo.gl", "ow.ly", "is.gd", "buff.ly",
    "cutt.ly", "rebrand.ly", "shorturl.at", "rb.gy", "tiny.cc", "s.id",
    "qr.ae", "v.gd", "clck.ru", "short.io",
}
_SUSPICIOUS_TLDS = {
    "xyz", "top", "click", "loan", "work", "zip", "mov", "gq", "tk", "ml",
    "cf", "ga", "buzz", "rest", "quest", "best", "online", "site", "fun",
    "icu", "cam", "sbs", "cfd", "bond", "skin", "hair",
}
_BRANDS = [
    "google", "youtube", "instagram", "facebook", "whatsapp", "amazon",
    "flipkart", "paytm", "phonepe", "gpay", "sbi", "hdfc", "icici",
    "axis", "kotak", "netflix", "microsoft", "apple", "telegram",
    "irctc", "uidai", "aadhaar", "pan", "bank",
]
_OFFICIAL_DOMAINS = {
    "google.com", "youtube.com", "instagram.com", "facebook.com",
    "whatsapp.com", "amazon.in", "amazon.com", "flipkart.com",
    "paytm.com", "phonepe.com", "sbi.co.in", "hdfcbank.com",
    "icicibank.com", "axisbank.com", "kotak.com", "netflix.com",
    "microsoft.com", "apple.com", "telegram.org", "irctc.co.in",
    "uidai.gov.in",
}

# (pattern, weight, finding label)
_TEXT_PATTERNS = [
    (r"\b(otp|one[- ]time password|verification code)\b.{0,40}\b(batao|share|send|bhejo|give|tell)\b"
     r"|\b(share|send|bhejo|batao)\b.{0,20}\b(otp|code|pin|cvv|password)\b",
     35, "OTP/code/password maanga ja raha hai — asli bank/company kabhi nahi maangti"),
    (r"\b(password|cvv|pin|atm pin|card number|account number)\b.{0,30}\b(batao|share|send|bhejo|enter|daalo|dalo)\b",
     35, "Password/CVV/PIN jaisi secret jaankari maangi ja rahi hai"),
    (r"\b(lottery|prize|jeet|won|winner|inaam|gift card|free iphone|free mobile)\b",
     25, "Lottery/prize/free gift ka laalach — classic scam pattern"),
    (r"\b(kyc|account band|account block|account freeze|account suspended|"
     r"account will be (closed|blocked|suspended)|turant update|verify now|"
     r"abhi verify|24 ghante|24 hours? (me|within)|last chance|aakhri mauka)\b",
     25, "Account band hone ka darr + turant action ka pressure (phishing style)"),
    (r"\b(double (your )?money|paise double|investment.{0,20}(profit|return)|"
     r"guaranteed (profit|return|income)|roz ke \d+|daily earning|"
     r"crypto.{0,20}(double|profit)|trading tips? guaranteed)\b",
     30, "Paise double / guaranteed profit wala scam pattern"),
    (r"\b(work from home|ghar baithe|part[- ]time job|online job).{0,40}"
     r"(registration fee|joining fee|security deposit|paise bhejo|pay)\b"
     r"|\b(registration fee|joining fee|security deposit)\b",
     25, "Job ke naam pe pehle paise maange ja rahe hain"),
    (r"\b(click (here|now|karo)|link pe click|link par click|abhi click)\b",
     10, "Link pe click karne ka pressure"),
    (r"\b(urgent|turant|abhi ke abhi|immediately|jaldi karo|offer khatm|"
     r"limited time|sirf aaj|only today)\b",
     10, "Urgency/jaldi ka pressure banaya ja raha hai"),
    (r"\b(apk|app) download\b.{0,30}\b(link|karo|install)\b|\.apk\b",
     20, "APK download karne ko kaha ja raha hai — Play Store ke bahar ka APK khatarnak ho sakta hai"),
    (r"\b(anydesk|teamviewer|screen share|remote access)\b",
     30, "Remote access app (AnyDesk/TeamViewer) lagane ko kaha ja raha hai — fraud ka common tareeka"),
    (r"\b(refund|paisa wapas|cashback).{0,30}\b(link|click|otp|pin|qr|scan)\b"
     r"|\b(qr code|qr) scan\b.{0,30}\b(paise|money|refund|receive)\b",
     25, "Refund/cashback ke naam pe link/QR/OTP — paisa lene ke liye QR scan kabhi nahi hota"),
    (r"\b(customs|parcel|courier|fedex|dhl).{0,40}\b(fee|charge|pay|paise|fine)\b",
     20, "Parcel/customs fee wala scam pattern"),
]


def _analyze_url(url: str):
    """Ek URL ke risk signals -> [(weight, finding), ...]"""
    findings = []
    full = url if url.lower().startswith("http") else "https://" + url
    try:
        parsed = urllib.parse.urlparse(full)
    except Exception:
        return [(15, f"Link samajh nahi aaya: {url[:60]}")]
    host = (parsed.hostname or "").lower()
    if not host:
        return findings
    if re.fullmatch(r"\d{1,3}(\.\d{1,3}){3}", host):
        findings.append((30, f"Link me website ke naam ki jagah IP address hai ({host}) — phishing me aisa hota hai"))
    if host in _SHORTENERS:
        findings.append((15, f"Chhota (shortened) link hai ({host}) — asli website chhupi hui hai"))
    tld = host.rsplit(".", 1)[-1] if "." in host else ""
    if tld in _SUSPICIOUS_TLDS:
        findings.append((15, f"Ajeeb domain ending (.{tld}) — scam sites aksar aisi use karti hain"))
    if "xn--" in host:
        findings.append((25, "Link me nakli akshar (punycode) hain — asli site jaisa dikhne ki koshish"))
    if host.count("-") >= 3:
        findings.append((10, f"Domain me bahut saare hyphen hain ({host})"))
    if len(host) > 40:
        findings.append((10, "Domain bahut lamba hai — asli brands ke domain chhote hote hain"))
    # Brand lookalike: brand ka naam hai par official domain nahi
    registrable = ".".join(host.split(".")[-2:]) if host.count(".") >= 1 else host
    if registrable not in _OFFICIAL_DOMAINS and not any(
            host == d or host.endswith("." + d) for d in _OFFICIAL_DOMAINS):
        for brand in _BRANDS:
            if brand in host.replace("-", "").replace(".", ""):
                findings.append((
                    30,
                    f"Link me '{brand}' naam hai par ye official website nahi hai ({host}) — nakli site ho sakti hai"))
                break
    if parsed.scheme == "http":
        findings.append((10, "Link http:// hai (https nahi) — surakshit connection nahi"))
    if "@" in (parsed.netloc or ""):
        findings.append((25, "Link me '@' wala trick hai — asli website chhupayi gayi hai"))
    return findings


def analyze_text(text: str) -> dict:
    """Text/message/link ka fraud-spam risk analysis.

    Returns {risk_score 0-100, risk_level, findings[], urls[], advice, note}
    """
    text = (text or "").strip()
    if not text:
        return {
            "risk_score": 0, "risk_level": "unknown",
            "findings": [], "urls": [],
            "advice": "Pehle koi message ya link paste karo, phir check karunga.",
            "note": _NOTE,
        }
    low = text.lower()
    findings = []
    score = 0
    for pattern, weight, label in _TEXT_PATTERNS:
        if re.search(pattern, low):
            score += weight
            findings.append(label)
    urls = _URL_RE.findall(text)
    urls = [u.rstrip(".,)") for u in urls][:10]
    for url in urls:
        for weight, label in _analyze_url(url):
            score += weight
            if label not in findings:
                findings.append(label)
    # Bahut saare links / caps / exclamation = spam style
    if len(urls) >= 3:
        score += 10
        findings.append("Message me bahut saare links hain — spam style")
    letters = [c for c in text if c.isalpha()]
    if len(letters) > 40 and sum(1 for c in letters if c.isupper()) / len(letters) > 0.6:
        score += 5
        findings.append("Poora message CAPS me hai — spam/scam style")

    score = min(score, 100)
    if score >= 60:
        level = "high"
        advice = ("🚨 Ye lagbhag pakka fraud/scam hai. Link pe click MAT karo, "
                  "koi OTP/password/paise mat do, message delete karke number block karo. "
                  "Agar paise ja chuke hain to turant bank ko call karo aur cybercrime.gov.in "
                  "ya 1930 pe report karo.")
    elif score >= 30:
        level = "medium"
        advice = ("⚠️ Isme fraud ke kuch signs hain. Link pe click mat karo. "
                  "Agar ye bank/company ka message lagta hai to unke official app/number se "
                  "khud check karo — message wale link/number pe bharosa mat karo. "
                  "OTP/password kabhi kisi ko mat batao.")
    elif score >= 10:
        level = "low"
        advice = ("Thoda sa shak hai par pakka fraud nahi lagta. Phir bhi link pe click "
                  "karne se pehle website ka naam dhyaan se dekho, aur OTP/password "
                  "kabhi share mat karo.")
    else:
        level = "safe"
        advice = ("✅ Is text me fraud/spam ke koi khaas signs nahi mile. "
                  "Phir bhi OTP/password kabhi kisi ko mat batao — asli bank kabhi nahi maangta.")
    return {
        "risk_score": score,
        "risk_level": level,
        "findings": findings,
        "urls": urls,
        "advice": advice,
        "note": _NOTE,
    }


_NOTE = ("Ye sirf is text/link ka analysis hai — phone ka full security scan "
         "nahi hai. Phone ke liye Play Protect (Play Store > profile > "
         "Play Protect) se scan karo.")
