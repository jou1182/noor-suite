# تشغيل منظومة النور في حاوية

الحاوية تشغّل البيت (NMIS) ومحركات المراحل الأربع على **بيانات مصطنعة فقط**، وتستمع على `127.0.0.1:5310` وحده (المبدأ V). لا تعرض شيئًا على الإنترنت، وتُفتح من جهازك عبر نفق SSH.

## على السيرفر (مرة واحدة)

1. انسخ المستودع على السيرفر في مجلد جديد، مثل `/opt/noor-suite`.
2. من داخل المجلد: `docker compose -f deploy/compose.yaml up -d --build`
3. تأكد أنها تعمل: `curl -s -o /dev/null -w "%{http_code}\n" -H "Host: noor.localhost:5310" http://127.0.0.1:5310/` ⇒ `302`

المشروع جديد ومنفصل (`noor-suite`): لا يلمس n8n ولا OpenClaw ولا SearXNG، ولا شبكاتها أو مجلداتها. البيانات والمفاتيح وكلمات المرور في مجلد الحاوية `noor-data` بصلاحية المالك فقط.

## على Hostinger (Docker Manager)

مدير Docker في Hostinger لا يبني صورًا، فالملف `deploy/compose.hostinger.yaml` يشغّل صورة `python:3.12-slim` الجاهزة، ويجلب نسخة مثبّتة (commit) من هذا المستودع العام مرة واحدة إلى مجلد البيانات، ثم يعمل بالمستخدم 10001. نُشر بهذا الملف يوم 2026-12-30 باسم المشروع `noor-suite`. لتحديث النسخة: غيّر `REF` في الملف وأعد إنشاء المشروع. الرجوع: أوقف أو احذف المشروع `noor-suite` من Docker Manager، ولا شيء غيره يتأثر.

اسم الحاوية على السيرفر: `noor-suite-noor-home-1`، فأمر كلمات المرور هناك:
`docker exec noor-suite-noor-home-1 cat /data/secrets/noor.env`

## الرابط العام (قرار المالك 2026-12-30)

- الرابط: https://noor.joutricks.cfd ، وسجله في Cloudflare من نوع A وبحالة DNS only.
- nginx على السيرفر فيه ملف واحد جديد `noor.joutricks.cfd` (نسخته في `deploy/proxy/`) بحد 10 محاولات دخول في الدقيقة، والشهادة من certbot وبتتجدد لوحدها.
- النسخة الاحتياطية لإعدادات nginx قبل الإضافة: `/root/noor-backups/nginx-20261230-140015.tgz`.
- الرجوع: امسح `/etc/nginx/sites-enabled/noor.joutricks.cfd` و`/etc/nginx/sites-available/noor.joutricks.cfd`، ثم `nginx -t && systemctl reload nginx`، وامسح سجل noor من Cloudflare.

## كلمات المرور

تُولَّد أول مرة في الملف `/data/secrets/noor.env` داخل مجلد الحاوية، ولا تُكتب في الكود ولا في المحادثة:
`docker compose -f deploy/compose.yaml exec noor-home cat /data/secrets/noor.env`
الحساب `pm` (مدير العروض) كلمته `NOOR_PW_PROPOSAL_MANAGER`.

## من جهازك (كل مرة)

1. افتح نفقًا: `ssh -L 5310:127.0.0.1:5310 root@<عنوان-السيرفر>`
2. افتح Chrome على `http://noor.localhost:5310`

## ما يلزم المالك قبل التجربة الكاملة

- **منح إنشاء المنافسات لحساب `pm`**: إجراء المالك المحلي (`python -m noor_registry.grant creation …`، 001 T030). مقصود ألا يُؤتمت.
- **حساب «معتمِد المراجعة»** معطّل حتى بوابة T073؛ بدونه لا تُعتمد أحكام الثغرات على السيرفر (الاختبار الآلي يغطيها).

## الرجوع

`docker compose -f deploy/compose.yaml down` يوقف الحاوية ويبقي البيانات؛ وإضافة `-v` تحذف مجلد البيانات أيضًا.
