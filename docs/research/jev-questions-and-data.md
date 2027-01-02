# How questions to Jev should be written, and what TypeSafe keeps

Research for [issue 24](https://github.com/auss/coding-rules/issues/24). All sources were accessed on 2027-01-02. They are TypeSafe's own public pages only. No call was made to the Jev API. The comparison uses this repository at commit `f3a0c32`.

Labels: **Documented** means a TypeSafe page says it. **Inferred** means it follows from a documented fact or from our code, but no page says it. **Not documented** means it was not found in the pages listed under [Sources](#sources).

## Summary

**Questions**

- There are four question types: Choice (one of a set), Score (a place on ordered levels), Noul (the probability of yes) and Box (a place in an image).
- TypeSafe advises one narrow judgment per question, many questions in one request, literal wording, and facts and rules kept in code.
- For a Choice, the probability of the picked option is how likely that option is to be right. `confidence` is only a rescaling of that probability, and TypeSafe advises putting the threshold on the probability.
- No threshold is right for everyone. TypeSafe says to start conservatively, set a higher one for riskier actions, and test on your own data.
- `jev-latest` is an alias that can move without notice in our code. The docs say it points to `jev-1.14.0` today. They advise a pinned version such as `jev-1.16.0` when thresholds are tuned.

**Data**

- **Kept how long:** no fixed period is published for a standard account. Content may be kept "only as long as reasonably necessary".
- **Training:** TypeSafe says Jev is not trained on inputs or outputs. The contract allows it only with the customer's prior consent.
- **Who can see it:** authorized staff with a need, and subprocessors. For individual users, staff may review content that automated tools flag.
- **Can it be changed:** yes. Zero data retention (ZDR) can be requested. The help center says it is free for every organization and can be applied retroactively, while the docs and the sales pages describe it as an enterprise or custom-plan feature.

**Compared with `tier.py`:** it already sends its questions together, names the state path in backticks and has a fallback for uncertain answers. It differs most in using an alias, using only Choice, packing many conditions into one option, putting the lightest option first, using a catch-all option, and applying the same threshold key to two different numbers.

## 1. Questions

### 1.1 Question types (documented)

| Type | Use it for | Returns | Limits |
| - | - | - | - |
| Choice | One of a known set "with no order between them" | `choice`, `probabilities`, `confidence` | 1 to 255 options |
| Score | A spectrum whose points you can describe | `score`, `legend`, `probabilities`, `confidence` | Up to 10 levels; should have at least 2 |
| Noul | "a clean yes/no question where the probability itself is the useful signal" | `noul`, 0 to 1, no `confidence` | One optional description each for yes and no |
| Box | Where something is in an image | `box`, `confidence` | Needs an opt-in header and Jev 1.14 or later |

Sources: [Primitives](https://docs.typesafe.ai/primitives), [Choice](https://docs.typesafe.ai/primitives/choice), [Score](https://docs.typesafe.ai/primitives/score), [Noul](https://docs.typesafe.ai/primitives/noul), [OpenAPI schema](https://api.typesafe.ai/openapi.json), [Models](https://docs.typesafe.ai/models).

Questions in one request are answered independently. One answer is never context for another. ([Primitives](https://docs.typesafe.ai/primitives))

### 1.2 Wording instructions (documented)

- Ask for a judgment "a knowledgeable person makes in a second given the right context". Split anything that depends on several factors. ([Primitives](https://docs.typesafe.ai/primitives))
- Be literal: "Jev answers the question you wrote, not the one you meant." State the exact condition and put boundary cases in the criteria. ([Model jaggedness](https://docs.typesafe.ai/model-jaggedness))
- Avoid double negatives and several hops of reasoning. ([Model jaggedness](https://docs.typesafe.ai/model-jaggedness))
- Name the part of the state to judge with a path in backticks, such as `ticket.messages[0].text`. ([Primitives](https://docs.typesafe.ai/primitives))
- The question ID is not sent to the model, so the instructions must be complete without it. ([Primitives](https://docs.typesafe.ai/primitives))
- For a Noul, ask one condition, and phrase it so that a high value means yes. ([Noul](https://docs.typesafe.ai/primitives/noul))
- Keep instructions and criteria consistent with each other. ([Model jaggedness](https://docs.typesafe.ai/model-jaggedness))
- Do not ask for what code can compute. Counting, arithmetic and date comparison are weak points. ([Judgments, not decisions](https://docs.typesafe.ai/best-practices/judgments-not-decisions), [Model jaggedness](https://docs.typesafe.ai/model-jaggedness)) The changelog says 1.16 is better at numbers. ([Changelog](https://docs.typesafe.ai/changelog))
- When a case fails, do not add a clause for it: "clauses like that tend to break on the next new input." Add a question, clarify which kind counts as yes, or adjust the rule in code. ([Decomposition](https://docs.typesafe.ai/best-practices/decomposition))

### 1.3 Wording options (documented)

- "The option names and their descriptions are both sent to the model, so write descriptions that separate the options from each other." ([Choice](https://docs.typesafe.ai/primitives/choice))
- Start with one line per option. If two options are confused, use an object that says what the option covers, what it is not for, and a few examples, with the same field names in every option. ([Choice](https://docs.typesafe.ai/primitives/choice), [Structure state and questions](https://docs.typesafe.ai/best-practices/structure-state-and-questions))
- A Choice always picks something, even when nothing fits. TypeSafe offers two remedies: a "companion Noul" that asks whether any option fits, or an extra option. ([Companion Noul](https://docs.typesafe.ai/patterns/companion-noul))
- An extra option works when it names one reason. One that covers several reasons, "such as `none of the above`, returns a probability that can't tell your code which one." It also changes the probabilities of the other options. ([Companion Noul](https://docs.typesafe.ai/patterns/companion-noul))
- Order can matter: "Jev leans toward the option that comes first." The advice is to reorder the options and check that the answer stays the same. ([Model jaggedness](https://docs.typesafe.ai/model-jaggedness))

### 1.4 State (documented)

- Send only what the questions need. Accuracy falls as unrelated detail grows. ([Structure state and questions](https://docs.typesafe.ai/best-practices/structure-state-and-questions), [Model jaggedness](https://docs.typesafe.ai/model-jaggedness))
- Use an object with descriptive names for most requests. ([State](https://docs.typesafe.ai/concepts/state))
- Text in the state can steer the answer, including "text that argues for its own classification". ([Model jaggedness](https://docs.typesafe.ai/model-jaggedness)) The changelog says 1.16 resists this better. ([Changelog](https://docs.typesafe.ai/changelog))

### 1.5 Probability and confidence (documented)

- **Probability** of the picked Choice option: "the probability that the chosen option is correct". ([Confidence](https://docs.typesafe.ai/confidence))
- This is a claim about groups of answers: outcomes given 0.8 "should occur about 80% of the time" for a well-calibrated model. It is "not a guarantee about any single answer". ([AI primer](https://docs.typesafe.ai/introduction/machine-learning-primer))
- **Confidence** shows how concentrated the probabilities are, "which is different from the probability that the selected answer is correct". ([Confidence](https://docs.typesafe.ai/confidence))
- For a Choice with `n` options, `confidence = (top probability - 1/n) / (1 - 1/n)`. Checking both numbers "adds no independent evidence". ([Confidence](https://docs.typesafe.ai/confidence))
- For a Score, confidence also counts how far apart the levels are, so it does add information there. ([Confidence](https://docs.typesafe.ai/confidence))

The same confidence therefore means a different probability when the number of options changes. Calculated from the formula:

| Options | Confidence 0.6 equals probability | Confidence 0.9 equals probability |
| - | - | - |
| 3 | 0.733 | 0.933 |
| 4 | 0.700 | 0.925 |

### 1.6 Choosing a threshold (documented)

- "The correct threshold values depend on your domain and the performance of the model for your use case. Start with conservative thresholds, test with your own data, and adjust as you observe results." ([Confidence](https://docs.typesafe.ai/confidence))
- Use a higher threshold for a riskier action, and give uncertain answers their own outcome. ([Routing by probability](https://docs.typesafe.ai/patterns/probability-routing))
- For a Choice, put it on the probability of the option the code will act on. For a Noul, use the value itself. For a Score that turns on one level, use that level's probability. ([Confidence](https://docs.typesafe.ai/confidence))
- Starting values for a Noul: 0.7 for yes, 0.3 for no, with the band between handled separately. "Avoid fitting thresholds closely to a handful of test cases." ([Noul](https://docs.typesafe.ai/primitives/noul))
- Choice examples use 0.67 or 0.7 as a lower bound, and 0.9 or 0.93 for the risky action. These are examples, not rules. ([Confidence](https://docs.typesafe.ai/confidence), [Routing by probability](https://docs.typesafe.ai/patterns/probability-routing))

**Not documented:** how many test cases are enough, a target error rate, or published calibration figures for a Jev version in the pages read.

### 1.7 Input limits (documented)

| Limit | Value |
| - | - |
| State plus all questions | 64k tokens |
| State plus any one question | 32k tokens |
| Both, with the header `TypeSafe-Danger-Zone-Long-Context: true` | 262k tokens |
| Number of questions | No separate limit |
| Body | 32 MiB, UTF-8 JSON |
| Nesting | 64 levels in each of `state`, `instructions` and `criteria` |
| Rate | Set per organization and shown in the console |

Sources: [Models](https://docs.typesafe.ai/models), [Errors](https://docs.typesafe.ai/api/errors). A request that is too long gets HTTP 400 with `max_tokens_exceeded`. TypeSafe calls long context a "Danger Zone" feature and says Jev "may become less accurate as a request gets longer".

**Not documented in the pages read:** a way to count tokens before sending.

### 1.8 Model versions (documented)

- Versioned IDs look like `jev-1.16.0`. The current ones are 1.16.0, 1.14.0 and 1.13.0. ([Models](https://docs.typesafe.ai/models))
- `jev-latest` is "the latest stable release" and is listed as `jev-1.14.0`. `jev-preview` is listed as `jev-1.16.0`. ([Models](https://docs.typesafe.ai/models), last changed 2026-12-30)
- "Aliases move when TypeSafe updates the target release, so answers from an alias can change without any change to your code." ([Models](https://docs.typesafe.ai/models))
- To pin, send the versioned ID in `model`. "This matters most when you have tuned probability or confidence thresholds against a specific release." ([Models](https://docs.typesafe.ai/models))
- The response's `model` field gives the version that answered. ([Models](https://docs.typesafe.ai/models))
- `jev-1.16.0` has long-term support: at least until 2028-12-16, with at least 12 months' notice before it is retired. ([Models](https://docs.typesafe.ai/models))
- "Answers and probabilities can shift between model versions." ([Changelog](https://docs.typesafe.ai/changelog))

**The sources differ on older versions.** The changelog says 1.14 and 1.13 "are not being deprecated with this release". The release post of 2026-12-16 says "We expect to give deprecation notices for both 1.13 and 1.14 in the next month". An earlier post gives the intended notice as 60 days for 1.13 and 30 days for 1.14. ([Changelog](https://docs.typesafe.ai/changelog), [Jev 1.16 post](https://typesafe.ai/blog/jev-1-16), [Jev 1.14 post](https://typesafe.ai/blog/jev-1-14))

**Not documented:** when `jev-latest` will move to 1.16. **Inferred:** it must move before 1.14 is retired, so it could be soon.

## 2. Data

### 2.1 Which document applies

- The [Master Customer Agreement](https://typesafe.ai/legal/mca) (MCA, last updated Dec 17, 2026) governs the API. The [Terms of Use](https://typesafe.ai/legal/terms) (last updated Sep 19, 2026) cover only the website.
- The [Data Processing Addendum](https://typesafe.ai/legal/data-processing) (DPA, last updated Dec 17, 2026) covers personal data and applies "if Customer is an entity".
- The [Privacy Policy](https://typesafe.ai/legal/privacy-policy) (last updated Dec 17, 2026) says: "If you use the Services as an individual and not on behalf of an organization, this Privacy Policy applies to the personal data in your Inputs and Outputs."
- The [ZDR Policy](https://typesafe.ai/legal/zdr) (last updated Dec 17, 2026) applies only after TypeSafe has confirmed ZDR for the account.

Which of these fits our account was not checked. "Input" includes both the state and the questions, as DPA Schedule I says.

### 2.2 Retention without ZDR

- Help center, changed 2026-12-17: "We don't publish a fixed retention period for standard usage. Data is kept only as long as reasonably necessary to provide the services, and deletion is available on request." ([How is submitted data used or retained?](https://help.typesafe.ai/articles/5974925716-how-is-submitted-data-used-or-retained))
- Privacy Policy, "Retention": "We retain personal data about you for as long as reasonably necessary to provide you with our Website and Services, or otherwise in support of our business or commercial purposes."
- MCA 11.3: "TypeSafe will be under no obligation to store or retain Customer Data and may delete Customer Data at any time in its sole discretion."
- MCA 5.1 lets TypeSafe use customer data "in perpetuity" for four purposes: "(i) to derive and generate Telemetry", "(ii) to monitor for fraud and abuse of the Services", "(iii) as necessary to comply with Laws", and "(iv) otherwise in accordance with Customer's instructions". This is a right of use, not a statement that all content is kept forever.
- DPA Schedule I, section 6 lists "Receipt and temporary storage of Input". No length is given.

**Deletion of single requests is not offered.** Help center, changed 2026-11-03: "We can't delete individual requests or data from specific dates. What we can do is apply zero data retention (ZDR) retroactively to your organization." ([How do I delete my data?](https://help.typesafe.ai/articles/7169691662-how-do-i-delete-my-data))

### 2.3 Training

- MCA 5.1: "The foregoing license does not grant TypeSafe the right to include Customer Data in a dataset used to modify the model weights of any artificial intelligence or machine learning models ("Model Training") without Customer's prior consent."
- DPA 2.7: "TypeSafe will not use Customer Personal Data to train, fine-tune, or otherwise modify the weights of any artificial intelligence or machine learning model, except with Customer's prior consent."
- Help center: "Jev is not trained on customer inputs or outputs. There's nothing to opt out of." ([How is submitted data used or retained?](https://help.typesafe.ai/articles/5974925716-how-is-submitted-data-used-or-retained))
- [Models](https://docs.typesafe.ai/models): "Jev is not trained on customer requests or responses."

**Other use to improve the service is allowed.** MCA 5.3 defines telemetry as "technical logs, hashes, summary statistics and classifications, metrics, and learnings related to Customer's use of the Services", which "TypeSafe may Process [...] without restriction, including to improve the Services or TypeSafe's other products and services."

The help center says "Telemetry doesn't include the content of your inputs or outputs." The [Trust Center controls](https://trust.typesafe.ai/controls) (no date for the text) say "Logs and telemetry contain no customer content". The MCA itself does not contain that limit. The ZDR Policy does, for ZDR accounts.

**There is also an opt-in.** The Jev 1.14 post (2026-10-14) says: "We've added an opt-in to allow you to help find model jaggedness with your queries. We will still not train on your queries, but this does make it easier for us to find issues and help debug your use cases." ([Post](https://typesafe.ai/blog/jev-1-14)) Where the setting is, its default for each account, and what it lets staff see are not documented in the pages read. "Opt-in" suggests it is off by default.

### 2.4 Who can see it

- **Staff.** DPA Schedule II, 2.1: access is limited to "TypeSafe employees, contractors, and authorized personnel who have a legitimate need to access such data to perform their obligations under the Agreement using role-based access controls."
- **Staff review of flagged content.** For individual users, the Privacy Policy allows "using automated tools and having our personnel review Inputs and Outputs that those tools flag."
- **Subprocessors.** The [list](https://trust.typesafe.ai/subprocessors) (no date on the list; its [latest update](https://trust.typesafe.ai/updates) is dated Oct 2, 2026) has eight entries:

| Subprocessor | Stated role for content | Location |
| - | - | - |
| Amazon Web Services | "Customer information for live requests is stored and processed on databases, caches and compute nodes within AWS" | USA |
| Modal, Nebius, CoreWeave | "Customer AI prompts are processed, but not stored, on compute nodes managed by" each | Worldwide |
| Cloudflare | Only "Cloud monitoring" on the list; the [Trust Center FAQ](https://trust.typesafe.ai/faq) says it "carries customer traffic across its network to our service" | Worldwide |
| Microsoft Azure, Google Cloud Platform | Only "Cloud provider" | Worldwide |
| Stripe | Payment and billing information | USA |

- **Authorities.** MCA 15.5 allows disclosure "if required by Law, subpoena, or court order", with advance notice where the law permits it.

### 2.5 Where it is processed

- `api.typesafe.ai` picks a region by location and load, and it can differ between requests. `api.us.typesafe.ai` processes only in the United States and costs 1.1 times the rate. ([Regional endpoints](https://docs.typesafe.ai/api/regional-endpoints))
- The Jev 1.16 post says the default endpoint will also process in the EU and APAC from mid-January 2027, not before January 16. ([Post](https://typesafe.ai/blog/jev-1-16))
- No EU-only endpoint is documented. The help center says EU and APAC endpoints are planned with "no confirmed timeline at this point". ([Data residency](https://help.typesafe.ai/articles/9159694888-do-you-offer-a-dpa-baa-scc-and-specific-data-residency-options))

### 2.6 What can be changed: ZDR

What it does, from the [ZDR Policy](https://typesafe.ai/legal/zdr):

- 2.1: "Process Input and Output solely through Transient Processing, and not write any Input or Output to persistent storage".
- 2.3: "Not use any Input or Output to train, fine-tune, evaluate, or otherwise improve any artificial intelligence or machine learning model".
- 2.4: "Not make any Input or Output available to TypeSafe personnel for review".
- 2.5: no telemetry from the content, "including any hashes, embeddings, summary statistics, or classifications of that content".

What remains:

- Section 3 keeps request metadata (such as time, request identifier, credentials used, model version, and number and type of questions), safety signals, and account and billing data.
- Section 6.1 lets TypeSafe preserve content "when investigating suspected abuse or violations of the Agreement in response to automatic abuse signals, metadata, or similar alerts" or to comply with the law.
- Text sent to support is outside ZDR (3.4).

How to get it:

- "Zero Data Retention (ZDR) is available by request." It needs a support request with the organization ID. After that it is shown under Settings, Organization in the console. ([Do you offer ZDR?](https://help.typesafe.ai/articles/9520184411-do-you-offer-zdr), changed 2026-11-04)
- It is for an account or organization. No setting for a single request is documented.

**The sources differ on who can have it:**

| Source | Words |
| - | - |
| [Help center](https://help.typesafe.ai/articles/5974925716-how-is-submitted-data-used-or-retained), changed 2026-12-17 | "It's free for every organization." |
| [Help center](https://help.typesafe.ai/articles/5940251166-does-typesafe-train-on-my-data), changed 2026-11-03 | "available to all organizations" |
| [Docs, Legal](https://docs.typesafe.ai/legal), changed 2026-12-29 | "We also offer zero data retention (ZDR) for enterprise customers." |
| [Pricing](https://typesafe.ai/pricing), no date | Listed under the custom plan, not under pay as you go |
| [Enterprise](https://typesafe.ai/enterprise), no date | "Zero data retention is available for enterprise customers." |

Only a request to TypeSafe can settle this.

## 3. Differences from `tier.py`

Line numbers are for [`skills/multi-llm-default/scripts/tier.py`](https://github.com/auss/coding-rules/blob/f3a0c32e0c388865d4187e34eb066889052bfd39/skills/multi-llm-default/scripts/tier.py) and [`factory/factory.yaml`](https://github.com/auss/coding-rules/blob/f3a0c32e0c388865d4187e34eb066889052bfd39/factory/factory.yaml). This is a list of differences, not of proven faults. Nothing here was measured.

| # | What we do | Where | What TypeSafe says |
| - | - | - | - |
| 1 | Send the alias `jev-latest` | `tier.py:18`, `:277` | Pin a version when thresholds are tuned (1.8) |
| 2 | Read only `answers`, so the version that answered is not kept | `tier.py:289` | The response's `model` field can be logged for this (1.8) |
| 3 | Ask all three questions as Choice | `tier.py:116`, `:274-276` | Noul fits yes/no, which review and tests are. Score fits ordered levels, which the tiers arguably are (1.1) |
| 4 | Put many conditions into one option. "Tiny" joins size, number of files, kind of edit and a list of exclusions | `factory.yaml:86-88`, `:90-91`, `:93-94` | One judgment per question, and join the answers in code (1.2) |
| 5 | Ask about "at most about 20 changed lines in one or two files" before the change exists | `factory.yaml:86` | Counting is a weak point, and facts belong in code (1.2). Inferred: here it is a forecast, because the state holds no diff |
| 6 | Ask which "rule" fits, including "when a rule's own exemption text excludes this task" | `tier.py:26-32` | Write directly and avoid indirection (1.2) |
| 7 | Name the options `rule_1`, `rule_2` and `default` | `tier.py:114-115` | Option names are sent to the model, and the examples use descriptive names (1.3). Our descriptions do start with a label such as "Tiny:" |
| 8 | Add the option "No listed rule applies to this task." | `tier.py:23`, `:115` | A catch-all cannot say which reason applied, and it shifts the other probabilities (1.3) |
| 9 | List the lightest option first: `tiny`, and `none` for review and tests | `factory.yaml:86`, `:90`, `:93`; order kept at `tier.py:114` | Jev leans toward the first option (1.3). Inferred: any such lean would favour less care |
| 10 | Use plain strings with exclusions inside the sentence | `factory.yaml:86-94` | Strings are a fine start. Objects with "what", "not for" and examples help when options are confused (1.3) |
| 11 | Without `min_confidence`, compare `confidence` with 0.6 | `tier.py:19`, `:182-184` | Use the picked option's probability (1.6). With four options, 0.6 equals a probability of 0.70 |
| 12 | Apply `min_confidence` to the probability for the tier, but to `confidence` for review and tests | `tier.py:185`, `:217-219` | The two numbers differ (1.5). So 0.9 means a probability of 0.90 for `tiny` and about 0.933 for `none` |
| 13 | Use fixed floors of 0.6 and 0.9, with no measurement named next to them | `tier.py:19-20`, `:105` | Test thresholds on your own data, and again for a new version (1.6, 1.8) |
| 14 | Send Request and Spec as one string, `task.brief` | `tier.py:84`, `:277` | Use named parts, and send only what each question needs (1.4) |
| 15 | Send pasted request text without telling Jev that it is material to judge | `tier.py:26-32`, `:62-84` | State text can steer the answer; be explicit in the criteria (1.4) |
| 16 | Do not check length. A request that is too long is reported only as `http 400` | `tier.py:232-234`, `:277-279` | The limit is 32k tokens per question, and the error body gives the reason (1.7) |
| 17 | Try once, with 5 seconds in total | `tier.py:21`, `:281-285` | Retry 429 and 529 with backoff. The official SDKs retry twice by default ([Errors](https://docs.typesafe.ai/api/errors)) |
| 18 | Use the default endpoint | `tier.py:22` | A US-only endpoint exists (2.5) |

**A side finding in our code (inferred, not run).** With today's rules, the fallback to a runner-up (`tier.py:186-197`) cannot succeed. Only `tiny` has its own floor. Every other option needs a probability of at least 0.6, but a runner-up can have at most about 0.5. So an unsure `tiny` always ends as "ambiguous".

**What already matches the advice:**

- All questions go in one request (`tier.py:274-277`).
- The state is an object, and the instructions name `task.brief` in backticks (`tier.py:26-32`, `:277`).
- The lighter outcomes need a higher threshold than the default one (`tier.py:19-20`, `factory.yaml:86`, `:90`, `:93`).
- Unsure answers get their own outcome instead of counting as a yes (`tier.py:182-191`, `:221-222`).
- Only the Request and Spec sections are sent (`tier.py:62-84`).

## 4. Not documented

- A retention period in days for a standard account.
- Which content is stored without ZDR, and whether that includes full request text.
- Details of the opt-in for sharing queries (2.3).
- Whether ZDR is open to a pay-as-you-go account; the sources differ (2.6).
- The date when `jev-latest` moves to 1.16, and the retirement dates of 1.13 and 1.14.
- Calibration figures for Jev, and a recommended size for a test set.
- Any advice specific to judging the size or risk of a code change.

## Sources

Dates for docs and help pages are the last-modified dates in the sites' own sitemaps, unless the page shows its own date.

| Document | Date |
| - | - |
| [Master Customer Agreement](https://typesafe.ai/legal/mca), [DPA](https://typesafe.ai/legal/data-processing), [Privacy Policy](https://typesafe.ai/legal/privacy-policy), [ZDR Policy](https://typesafe.ai/legal/zdr) | Dec 17, 2026 (on the page) |
| [Terms of Use](https://typesafe.ai/legal/terms) | Sep 19, 2026 (on the page) |
| [Models](https://docs.typesafe.ai/models), [Primitives](https://docs.typesafe.ai/primitives), [Choice](https://docs.typesafe.ai/primitives/choice), [Score](https://docs.typesafe.ai/primitives/score), [Noul](https://docs.typesafe.ai/primitives/noul), [State](https://docs.typesafe.ai/concepts/state), [Errors](https://docs.typesafe.ai/api/errors), [AI primer](https://docs.typesafe.ai/introduction/machine-learning-primer) | 2026-12-30 |
| [Judgments, not decisions](https://docs.typesafe.ai/best-practices/judgments-not-decisions), [Decomposition](https://docs.typesafe.ai/best-practices/decomposition), [Structure state and questions](https://docs.typesafe.ai/best-practices/structure-state-and-questions) | 2026-12-30 |
| [Confidence](https://docs.typesafe.ai/confidence), [Companion Noul](https://docs.typesafe.ai/patterns/companion-noul), [Routing by probability](https://docs.typesafe.ai/patterns/probability-routing), [Changelog](https://docs.typesafe.ai/changelog), [Legal](https://docs.typesafe.ai/legal) | 2026-12-29 |
| [Regional endpoints](https://docs.typesafe.ai/api/regional-endpoints) | 2026-12-16 |
| [Model jaggedness](https://docs.typesafe.ai/model-jaggedness) | 2026-11-12, so before Jev 1.16 |
| [OpenAPI schema](https://api.typesafe.ai/openapi.json) | Version 0.2.0, no date |
| [Jev 1.16 post](https://typesafe.ai/blog/jev-1-16), [Jev 1.14 post](https://typesafe.ai/blog/jev-1-14) | Dec 16, 2026 and Oct 14, 2026 (on the page) |
| Help center: [data use and retention](https://help.typesafe.ai/articles/5974925716-how-is-submitted-data-used-or-retained), [data residency](https://help.typesafe.ai/articles/9159694888-do-you-offer-a-dpa-baa-scc-and-specific-data-residency-options) | 2026-12-17 (the second page shows "16 days ago") |
| Help center: [ZDR](https://help.typesafe.ai/articles/9520184411-do-you-offer-zdr), [training](https://help.typesafe.ai/articles/5940251166-does-typesafe-train-on-my-data), [deletion](https://help.typesafe.ai/articles/7169691662-how-do-i-delete-my-data) | 2026-11-04, 2026-11-03, 2026-11-03 |
| [Trust Center](https://trust.typesafe.ai) | No date on the text |
| [Pricing](https://typesafe.ai/pricing), [Enterprise](https://typesafe.ai/enterprise) | No date |

Not read: the console (needs an account), the SOC 2 report (needs a request), and the SDK source code. Some answers in the FAQ on the enterprise and pricing pages open only on click and were not in the page text.
