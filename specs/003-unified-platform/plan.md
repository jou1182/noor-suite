# Implementation Plan: 003 — منصة واحدة لكل المراحل

**Spec**: [spec.md](spec.md) · **Branch**: `003-unified-platform` · **Date**: 2026-12-30

## Summary
الأساس `noor-suite` (البيت NMIS + العقود + الدخول الموحد + أدوات اللقطات). يُستكمل بالترتيب: (1) ما لا ينتظر المالك في البيت والمشغّل والعقود، (2) استلام كل منصة بعد بوابتها بأدوات `tools/snapshot` الموجودة، (3) وصلات الخيط الواحد، (4) الإفصاح.

## Technical Context
Python 3.11+ (Flask للبيت، FastAPI لـ JoUReady)، Node 22+ (الرادار والتحليل السريع)، SQLite، Ed25519 (`cryptography`)، Windows 11 للتشغيل، CI على Ubuntu. لا اعتمادية جديدة في 003.

## Constitution Check
| المبدأ | الحكم |
|---|---|
| I الاعتماد البشري | PASS — البوابة بقرار المالك وحده (T029 في 002) |
| III لا أسرار | PASS — لا مفاتيح؛ المشغّل يقرأ المتغيرات ولا قيم افتراضية |
| V البيانات المحلية | PASS — المزود السحابي يُرفض في المشغّل؛ FR-303 ينتظر قرارًا |
| VI العقود | PASS — لا عقد جديد في 003 |
| X ادعاءات صادقة | PASS — أرقام الاختبارات في سجل التنفيذ بتاريخها وأمرها |
| XI المواصفة أولًا | PASS — 003 تشير إلى مهام 002 ولا تحذف منها |
| حدّ Claude (002 plan) | PASS — لا يفتح Claude محتوى لقطة غير منقّحة؛ التجهيز بأوامر آلية |

## Phases
1. **البيت والمشغّل (بلا بوابات)**: 002 T029–T030، T035–T036، T042 — **مُنجزة 2026-12-30**؛ ثم T008 (جدول المُنتِج/المستهلك حيث المُنتِج موجود).
2. **استلام اللقطات (بعد بوابات المالك)**: الرادار T049–T051، JoUReady T054–T055، ATPAS T057–T058، التحليل السريع T059–T062 أو بديل FR-303.
3. **الخيط**: 001 US1–US4 على المنصات المستلمة، وFR-304.
4. **الإفصاح**: البيت يعكس سجل البوابات (SC-301).

## سجل التنفيذ
| التاريخ | الأمر | النتيجة |
|---|---|---|
| 2026-12-30 | `pytest packages platforms tools/tests tests/support --ignore=platforms/nmis/full` (Python 3.13، Linux، قبل 003) | 603 نجح، 1 فشل (`test_select_negation_and_private_report`: ترتيب التقرير يتبع نظام الملفات)، 2 متخطى |
| 2026-12-30 | `pytest platforms/nmis/tests` بعد إصلاح الترتيب وشريحة البيت | 345 نجح، 2 متخطى |
| 2026-12-30 | `pytest packages/noor_runtime` بعد المشغّل | 19 نجح |
| 2026-12-30 | `pytest platforms/nmis/tests/test_contract_producers.py` | 23 نجح |
| 2026-12-30 | `pytest platforms/nmis/tests/test_gap_flow.py test_routes_authz.py test_tender_approval.py` | 33 نجح |
| 2026-12-30 | `pytest packages platforms tools/tests tests/support tests/e2e --ignore=platforms/nmis/full` (بعد الخيط الكامل) | 680 نجح، 2 متخطى |
| 2026-12-30 | المجموعة كاملة بعد الرادار والتحليل والنشر | 691 نجح، 2 متخطى |
