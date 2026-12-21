"""Fixed wording, used when the model gives none or its text fails the ledger
check. Three languages: English, Amharic, Amharic in Latin letters."""

from datetime import date

from .money import fmt


def day(d: date, lang: str) -> str:
    return f"{d.day} {d:%b %Y}" if lang == "en" else f"{d:%d/%m/%Y}"


T = {
    "reminder.before": {
        "en": "Hello {name}, a friendly heads-up: {code} for {amount} birr is due on {due}.",
        "am": "ሰላም {name}፣ ለማስታወስ ያህል፦ {code} {amount} ብር የሚከፈልበት ቀን {due} ነው።",
        "am-latn": "Selam {name}, lemastawes yahil: {code} {amount} birr yemikefelibet ken {due} new."},
    "reminder.due": {
        "en": "Hello {name}, {code} for {amount} birr is due today, {due}.",
        "am": "ሰላም {name}፣ {code} {amount} ብር የሚከፈለው ዛሬ {due} ነው።",
        "am-latn": "Selam {name}, {code} {amount} birr yemikefelew zare {due} new."},
    "reminder.late": {
        "en": "Hello {name}, {code} for {amount} birr was due on {due} and is still open. Please pay as soon as you can, or tell us which day suits you.",
        "am": "ሰላም {name}፣ {code} {amount} ብር መከፈል የነበረበት {due} ነበር፣ እስካሁን አልተከፈለም። እባክዎ በቶሎ ይክፈሉ ወይም የሚመችዎትን ቀን ይንገሩን።",
        "am-latn": "Selam {name}, {code} {amount} birr mekefel yeneberebet {due} neber, eskahun altekefelem. Ebakwo betolo yikfelu weyim yemimechwotin ken yingerun."},
    "reminder.final": {
        "en": "{name}, this is a final notice: {code} for {amount} birr was due on {due}. Please pay {amount} birr now or contact us.",
        "am": "{name}፣ ይህ የመጨረሻ ማስታወቂያ ነው፦ {code} {amount} ብር መከፈል የነበረበት {due} ነበር። እባክዎ {amount} ብር አሁን ይክፈሉ ወይም ያግኙን።",
        "am-latn": "{name}, yih yemecheresha mastaweqiya new: {code} {amount} birr mekefel yeneberebet {due} neber. Ebakwo {amount} birr ahun yikfelu weyim yagignun."},
    "link": {"en": "Pay here: {url}", "am": "እዚህ ይክፈሉ፦ {url}", "am-latn": "Ezih yikfelu: {url}"},
    "stop_hint": {"en": "Reply STOP to stop these messages.", "am": "መልእክት ለማቆም STOP ብለው ይመልሱ።",
                  "am-latn": "Melikt lemakom STOP bilew yimelisu."},
    "reply.promise": {
        "en": "Thank you {name}. Noted: {amount} birr for {code} on {due}.",
        "am": "እናመሰግናለን {name}። ተመዝግቧል፦ ለ {code} {amount} ብር በ {due}።",
        "am-latn": "Enameseginalen {name}. Temezgibwal: le {code} {amount} birr be {due}."},
    "reply.ask_date": {
        "en": "Thank you {name}. Which day will you pay, and how much? Please write the date as day/month.",
        "am": "እናመሰግናለን {name}። በየትኛው ቀን እና ምን ያህል ይከፍላሉ? እባክዎ ቀኑን በቁጥር (ቀን/ወር) ይጻፉ።",
        "am-latn": "Enameseginalen {name}. Beyetignaw ken ena min yahil yikefilalu? Ebakwo kenun bekutir (ken/wer) yitsafu."},
    "reply.plan_wait": {
        "en": "Thank you {name}. We have passed your proposal to the owner and will answer soon.",
        "am": "እናመሰግናለን {name}። ጥያቄዎን ለባለቤቱ አስተላልፈናል፣ በቅርቡ እንመልሳለን።",
        "am-latn": "Enameseginalen {name}. Tiyakewon lebalebetu astelalfenal, bekirbu enimelisalen."},
    "reply.plan_ask": {
        "en": "Thank you for telling us, {name}. How would you like to pay? For example: how much on which date, and the rest on which date.",
        "am": "ስለነገሩን እናመሰግናለን {name}። እንዴት መክፈል ይፈልጋሉ? ለምሳሌ፦ ምን ያህል በየትኛው ቀን፣ ቀሪውን በየትኛው ቀን።",
        "am-latn": "Silenegerun enameseginalen {name}. Endet mekfel yifeligalu? Lemisale: min yahil beyetignaw ken, kerewn beyetignaw ken."},
    "reply.plan_limits": {
        "en": "Thank you {name}. We can only pass on a plan with a first payment of at least {amount} birr, finished by {due}. Can you suggest one?",
        "am": "እናመሰግናለን {name}። የመጀመሪያው ክፍያ ቢያንስ {amount} ብር ሆኖ እስከ {due} የሚጠናቀቅ እቅድ ብቻ ነው የምናስተላልፈው። እባክዎ እንዲህ ያለ ያቅርቡ።",
        "am-latn": "Enameseginalen {name}. Yemejemeriyaw kifya biyans {amount} birr hono eske {due} yemitenakek ekid bicha new yemnastelalfew. Ebakwo endih yale yakirbu."},
    "reply.says_paid": {
        "en": "Thank you {name}. We are checking, and will confirm here as soon as the payment shows on our side.",
        "am": "እናመሰግናለን {name}። እያጣራን ነው፣ ክፍያው እንደታየን እዚሁ እናረጋግጣለን።",
        "am-latn": "Enameseginalen {name}. Eyatarran new, kifyaw endetayen ezihu enaregagitalen."},
    "reply.dispute": {
        "en": "Sorry about that, {name}. We have told the owner, and reminders for {code} are paused until it is sorted out.",
        "am": "ይቅርታ {name}። ለባለቤቱ አሳውቀናል፣ የ {code} ማስታወሻዎች እስኪጣራ ቆመዋል።",
        "am-latn": "Yikirta {name}. Lebalebetu asawikenal, ye {code} mastaweshawoch eskitara komewal."},
    "reply.owed": {"en": "{name}, you owe {total} birr in total:", "am": "{name}፣ በጠቅላላ {total} ብር አለብዎት፦",
                   "am-latn": "{name}, betekilala {total} birr alebwot:"},
    "reply.item": {"en": "{code}: {amount} birr, due {due}", "am": "{code}፦ {amount} ብር፣ የሚከፈልበት {due}",
                   "am-latn": "{code}: {amount} birr, yemikefelibet {due}"},
    "reply.nothing_owed": {"en": "{name}, you owe nothing right now. Thank you!", "am": "{name}፣ አሁን ምንም እዳ የለብዎትም። እናመሰግናለን!",
                           "am-latn": "{name}, ahun minim eda yelebwotim. Enameseginalen!"},
    "reply.other": {
        "en": "Thank you {name}. If you want to pay or ask about an invoice, just write here.",
        "am": "እናመሰግናለን {name}። ለመክፈል ወይም ስለ ደረሰኝ ለመጠየቅ እዚህ ይጻፉልን።",
        "am-latn": "Enameseginalen {name}. Lemekfel weyim sile invoice lemeteyek ezih yitsafulin."},
    "stopped": {
        "en": "You will get no more messages from us here. Write START to turn them back on.",
        "am": "ከዚህ በኋላ መልእክት አንልክም። እንደገና ለመጀመር START ብለው ይጻፉ።",
        "am-latn": "Kezih behuala melikt anilikim. Endegena lemejemer START bilew yitsafu."},
    "started": {"en": "Welcome {name}. Invoices and payment links from {business} will arrive here.",
                "am": "እንኳን ደህና መጡ {name}። የ {business} ደረሰኞች እና የክፍያ ሊንኮች እዚህ ይደርስዎታል።",
                "am-latn": "Enkuan dehna metu {name}. Ye {business} invoice ena yekifya linkoch ezih yidersiwotal."},
    "thanks": {
        "en": "Thank you {name}! We received {amount} birr.",
        "am": "እናመሰግናለን {name}! {amount} ብር ደርሶናል።",
        "am-latn": "Enameseginalen {name}! {amount} birr dersonal."},
    "thanks.paid": {"en": "{codes} is fully paid.", "am": "{codes} ሙሉ በሙሉ ተከፍሏል።", "am-latn": "{codes} mulu bemulu tekeflowal."},
    "thanks.credit": {"en": "{amount} birr is kept as credit for your next invoice.", "am": "{amount} ብር ለቀጣይ ደረሰኝዎ ተቀምጧል።",
                      "am-latn": "{amount} birr leketay invoicewo tekemtwal."},
    "plan.offer": {"en": "{name}, the owner agreed to your payment plan for {code}:", "am": "{name}፣ ባለቤቱ የ {code} የክፍያ እቅድዎን ተቀብለዋል፦",
                   "am-latn": "{name}, balebetu ye {code} yekifya ekidwon tekeblewal:"},
    "plan.item": {"en": "{n}) {amount} birr by {due}", "am": "{n}) {amount} ብር እስከ {due}", "am-latn": "{n}) {amount} birr eske {due}"},
    "plan.declined": {
        "en": "{name}, the owner can't agree to that plan. Please write to us with another proposal for {code}.",
        "am": "{name}፣ ባለቤቱ እቅዱን መቀበል አልቻሉም። እባክዎ ለ {code} ሌላ ሀሳብ ይጻፉልን።",
        "am-latn": "{name}, balebetu ekidun mekebel alchalum. Ebakwo le {code} lela hasab yitsafulin."},
}


def text(template: str, lang: str, **values) -> str:
    for k, v in values.items():
        if isinstance(v, date):
            values[k] = day(v, lang)
        elif isinstance(v, int) and k in ("amount", "total"):
            values[k] = fmt(v)
    options = T[template]
    return options.get(lang, options["en"]).format(**values)
