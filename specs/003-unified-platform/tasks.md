# Tasks: 003 — منصة واحدة لكل المراحل

المرجع الكامل لكل مهمة هو 002 tasks.md؛ هنا ترتيب 003 وحالتها فقط.

## Phase 1 — البيت والمشغّل (Claude، بلا بوابات)
- [x] S301 إصلاح ترتيب تقرير الانتقاء في `tools/snapshot/selection.py` (اختبار كان يفشل حسب نظام الملفات)
- [x] S302 = 002 T029/T030 أدلة `passed` وقرار البوابة بالمالك وحده
- [x] S303 = 002 T035/T036 الإطار المعزول ورسائل `postMessage` المغلقة و`frame-src`
- [x] S304 = 002 T042 المشغّل الموحد `launcher/noor-suite.ps1` + `noor_runtime.launcher`
- [x] S305 = 002 T008 (المُنتِجات الموجودة: `principal` لكل دور ومنصة ويب، `authz-decision`، `platform-status`، `identity-profile`، `labels`، `snapshot-manifest`؛ الباقي مع مُنتِجيه) اختبارات المُنتِج/المستهلك للعقود التي مُنتِجها موجود (`platform-status`، `principal`، `authz-decision`، `identity-profile`، `labels`، `snapshot-manifest`)

## Phase 2 — بوابات المالك (م. يوسف)
- [ ] S310 (م. يوسف) 002 T047 خط أساس اختبارات NMIS الكامل
- [ ] S311 (م. يوسف) 002 T048 بوابة RAD-02 للرادار
- [ ] S312 (م. يوسف) 002 T052–T053 JoUReady: إذن القراءة وEXP-JR-TEMPLATE
- [ ] S313 (م. يوسف) 002 T056 EXP-ATPAS-LICENSE
- [ ] S314 (م. يوسف) 002 T041 ملف الأسماء الممنوعة، وT034 الشعار
- [ ] S315 (م. يوسف) FR-303 اختيار محرك تحليل الكراسة

## Phase 3 — الاستلام والخيط (Claude بعد كل بوابة)
- [ ] S320 الرادار 002 T049–T051 بعد S311
- [ ] S321 JoUReady 002 T054–T055 وT072–T076 بعد S312
- [ ] S322 ATPAS 002 T057–T058 بعد S313
- [ ] S323 تحليل الكراسة حسب S315
- [x] S324 FR-304 (جانب NMIS: قرار الحكم من `review_approver` ثم المهمة من `approver`، وربط المهمة القائمة بنفس المفتاح؛ `test_gap_flow.py`) ثغرات JoUReady إلى مقترحات مهام في NMIS
- [x] S325 الخيط الواحد US1 بدليل لكل وصلة (`tests/e2e/test_single_thread.py`: مرشَّح ← قبول ومهام ← بناء Word ← مراجعة وختم ← قراران ← مهام الثغرات)

## Phase 4 — امتداد مستقبلي (لا يُبنى)
- [ ] S330 مواصفة مستقلة للعروض المالية (FR-307)
