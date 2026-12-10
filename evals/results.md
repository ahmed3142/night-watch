
## Run 2026-12-10T18:48:54 (49 cases, samples=1)

| model | accuracy | tree ok | outcome ok | compile failures | p50 s | p95 s |
|---|---|---|---|---|---|---|
| gpt-4.1 | 49/49 (100.0%) | 49/49 | 49/49 | 0 | 1.12 | 1.72 |
| gpt-4.1 | 49/49 (100.0%) | 49/49 | 49/49 | 0 | 1.11 | 1.56 |
| gpt-4.1-mini | 46/49 (93.9%) | 46/49 | 49/49 | 0 | 1.83 | 2.35 |
| gpt-5.4-mini | 46/49 (93.9%) | 46/49 | 49/49 | 0 | 1.24 | 1.50 |
| gpt-5.4-mini@low | 47/49 (95.9%) | 47/49 | 49/49 | 0 | 1.68 | 2.23 |
| gpt-5.4 | 49/49 (100.0%) | 49/49 | 49/49 | 0 | 1.54 | 2.08 |

Failures:

- `gpt-4.1-mini` c22-undefined-card-20m: expected `{"any":[{"fact":"UNDEFINED","op":"gte","value":5},{"fact":"f.small_card_10m","op":"gte","value":3}]}` got `{"any":[{"fact":"f.card_count_10m","op":"gte","value":5},{"fact":"f.small_card_10m","op":"gte","value":3}]}`
- `gpt-4.1-mini` h02-typed-string-false-null: expected `{"any":[{"fact":"event.device_id","op":"eq","value":null},{"fact":"event.success","op":"eq","value":"false"}]}` got `{"any":[{"fact":"event.device_id","op":"is_missing","value":null},{"fact":"event.success","op":"eq","value":false}]}`
- `gpt-4.1-mini` h05-first-seen-missing-bangla-name: expected `{"all":[{"fact":"event.counterparty.first_seen","op":"is_missing","value":null},{"fact":"event.counterparty.name","op":"contains_any","value":["Traders","এন্টারপ্রাইজ"]}]}` got `{"all":[{"fact":"counterparty.first_seen_days","op":"is_missing","value":null},{"fact":"event.counterparty.name","op":"contains_any","value":["Traders","এন্টারপ্রাইজ"]}]}`
- `gpt-5.4-mini` c22-undefined-card-20m: expected `{"any":[{"fact":"UNDEFINED","op":"gte","value":5},{"fact":"f.small_card_10m","op":"gte","value":3}]}` got `{"any":[{"fact":"f.card_30m","op":"gte","value":5},{"fact":"f.small_card_10m","op":"gte","value":3}]}`
- `gpt-5.4-mini` c26-empty-not-in: expected `{"all":[{"fact":"event.source_country","op":"not_in","value":[]},{"fact":"event.type","op":"eq","value":"REMITTANCE_IN"}]}` got `{"fact":"event.type","op":"eq","value":"REMITTANCE_IN"}`
- `gpt-5.4-mini` h05-first-seen-missing-bangla-name: expected `{"all":[{"fact":"event.counterparty.first_seen","op":"is_missing","value":null},{"fact":"event.counterparty.name","op":"contains_any","value":["Traders","এন্টারপ্রাইজ"]}]}` got `{"all":[{"fact":"counterparty.first_seen_days","op":"is_missing","value":null},{"fact":"event.counterparty.name","op":"contains_any","value":["Traders","এন্টারপ্রাইজ"]}]}`
- `gpt-5.4-mini@low` c14-banglish-last-memos: expected `{"all":[{"any":[{"fact":"f.last_memo","op":"eq","value":"Gift"},{"fact":"f.last_out_memo","op":"contains_any","value":["bkash koro","taka lagbe","OTP din"]}]},{"fact":"event.type","op":"eq","value":"MFS_CASHOUT"}]}` got `{"all":[{"any":[{"fact":"f.last_out_memo","op":"contains_any","value":["bkash koro","taka lagbe","OTP din"]},{"fact":"f.last_out_memo","op":"eq","value":"Gift"}]},{"fact":"event.type","op":"eq","value":"MFS_CASHOUT"}]}`
- `gpt-5.4-mini@low` h05-first-seen-missing-bangla-name: expected `{"all":[{"fact":"event.counterparty.first_seen","op":"is_missing","value":null},{"fact":"event.counterparty.name","op":"contains_any","value":["Traders","এন্টারপ্রাইজ"]}]}` got `{"all":[{"fact":"UNDEFINED","op":"is_missing","value":null},{"fact":"event.counterparty.name","op":"contains_any","value":["Traders","এন্টারপ্রাইজ"]}]}`

## Run 2026-12-10T18:49:45 (49 cases, samples=1)

| model | accuracy | tree ok | outcome ok | compile failures | p50 s | p95 s |
|---|---|---|---|---|---|---|
| gpt-4.1 | 49/49 (100.0%) | 49/49 | 49/49 | 0 | 1.13 | 1.57 |
| gpt-4.1-mini | 47/49 (95.9%) | 47/49 | 49/49 | 0 | 1.91 | 2.70 |
| gpt-5.4-mini | 46/49 (93.9%) | 46/49 | 49/49 | 0 | 1.22 | 1.52 |
| gpt-5.4-mini@low | 47/49 (95.9%) | 47/49 | 49/49 | 0 | 1.59 | 2.22 |

Failures:

- `gpt-4.1-mini` c16-not-group-home-login: expected `{"all":[{"fact":"f.out_sum_60m","op":"gte","value":150000},{"not":{"all":[{"fact":"f.mins_since_login","op":"lt","value":60},{"fact":"txn.geo_is_home","op":"eq","value":true}]}}]}` got `{"all":[{"fact":"f.out_cnt_60m","op":"gte","value":150000},{"not":{"all":[{"fact":"f.mins_since_login","op":"lt","value":60},{"fact":"txn.geo_is_home","op":"eq","value":true}]}}]}`
- `gpt-4.1-mini` h02-typed-string-false-null: expected `{"any":[{"fact":"event.device_id","op":"eq","value":null},{"fact":"event.success","op":"eq","value":"false"}]}` got `{"any":[{"fact":"event.device_id","op":"eq","value":null},{"fact":"event.success","op":"eq","value":false}]}`
- `gpt-5.4-mini` c09-away-at-night: expected `{"all":[{"fact":"event.amount","op":"gt","value":20000},{"fact":"txn.geo_is_home","op":"eq","value":false},{"fact":"txn.hour","op":"lt","value":5}]}` got `{"all":[{"fact":"event.amount","op":"gt","value":20000},{"fact":"txn.hour","op":"lt","value":5},{"not":{"fact":"txn.geo_is_home","op":"eq","value":true}}]}`
- `gpt-5.4-mini` c35-out-velocity-inc: expected `{"all":[{"fact":"f.out_cnt_60m","op":"gte","value":8},{"fact":"f.out_sum_30m_inc","op":"gte","value":100000}]}` got `{"all":[{"fact":"UNDEFINED","op":"gte","value":8},{"fact":"f.out_sum_30m_inc","op":"gte","value":100000}]}`
- `gpt-5.4-mini` c37-payee-senders: expected `{"any":[{"all":[{"fact":"counterparty.first_seen_days","op":"lte","value":2},{"fact":"f.cp_senders_30m","op":"gte","value":3}]},{"fact":"f.payers_60m","op":"gte","value":4},{"fact":"f.senders_15m","op":"gte","value":3}]}` got `{"any":[{"all":[{"fact":"counterparty.first_seen_days","op":"lte","value":2},{"fact":"f.senders_to_cp_60m","op":"gte","value":3}]},{"fact":"f.payers_60m","op":"gte","value":4},{"fact":"f.senders_15m","op":"gte","value":3}]}`
- `gpt-5.4-mini@low` c14-banglish-last-memos: expected `{"all":[{"any":[{"fact":"f.last_memo","op":"eq","value":"Gift"},{"fact":"f.last_out_memo","op":"contains_any","value":["bkash koro","taka lagbe","OTP din"]}]},{"fact":"event.type","op":"eq","value":"MFS_CASHOUT"}]}` got `{"all":[{"any":[{"fact":"f.last_out_memo","op":"contains_any","value":["bkash koro","taka lagbe","OTP din"]},{"fact":"f.last_out_memo","op":"eq","value":"Gift"}]},{"fact":"event.type","op":"eq","value":"MFS_CASHOUT"}]}`
- `gpt-5.4-mini@low` c17-depth5-new-payee-rail: expected `{"all":[{"any":[{"all":[{"fact":"counterparty.is_new","op":"eq","value":true},{"not":{"fact":"event.rail","op":"in","value":["INTERNAL","NPSB"]}}]},{"fact":"f.senders_to_cp_60m","op":"gte","value":5}]},{"fact":"event.type","op":"eq","value":"TRANSFER"}]}` got `{"all":[{"any":[{"all":[{"fact":"counterparty.is_new","op":"eq","value":true},{"fact":"event.rail","op":"not_in","value":["INTERNAL","NPSB"]}]},{"fact":"f.senders_to_cp_60m","op":"gte","value":5}]},{"fact":"event.type","op":"eq","value":"TRANSFER"}]}`

## Run 2026-12-10T18:50:25 (49 cases, samples=1)

| model | accuracy | tree ok | outcome ok | compile failures | p50 s | p95 s |
|---|---|---|---|---|---|---|
| gpt-4.1 | 49/49 (100.0%) | 49/49 | 49/49 | 0 | 1.14 | 1.71 |
| gpt-4.1-mini | 45/49 (91.8%) | 45/49 | 49/49 | 0 | 1.88 | 2.46 |
| gpt-5.4-mini | 47/49 (95.9%) | 47/49 | 49/49 | 0 | 1.16 | 1.65 |
| gpt-5.4-mini@low | 48/49 (98.0%) | 48/49 | 49/49 | 0 | 1.61 | 2.33 |

Failures:

- `gpt-4.1-mini` c22-undefined-card-20m: expected `{"any":[{"fact":"UNDEFINED","op":"gte","value":5},{"fact":"f.small_card_10m","op":"gte","value":3}]}` got `{"any":[{"fact":"f.card_count_10m","op":"gte","value":5},{"fact":"f.small_card_10m","op":"gte","value":3}]}`
- `gpt-4.1-mini` c39-transfer-max-geo: expected `{"all":[{"fact":"event.geo","op":"neq","value":"Dhaka"},{"fact":"f.cust_amt_60m","op":"gt","value":200000},{"fact":"f.mins_since_out","op":"lte","value":2},{"fact":"f.tr_max_60m","op":"gte","value":80000}]}` got `{"all":[{"fact":"f.cust_amt_60m","op":"gt","value":200000},{"fact":"f.mins_since_out","op":"lte","value":2},{"fact":"f.tr_max_60m","op":"gte","value":80000},{"not":{"fact":"event.geo","op":"eq","value":"Dhaka"}}]}`
- `gpt-4.1-mini` h02-typed-string-false-null: expected `{"any":[{"fact":"event.device_id","op":"eq","value":null},{"fact":"event.success","op":"eq","value":"false"}]}` got `{"any":[{"fact":"event.device_id","op":"eq","value":null},{"fact":"event.success","op":"eq","value":false}]}`
- `gpt-4.1-mini` h03-hour-in-mixed-list: expected `{"all":[{"fact":"event.merchant.country","op":"in","value":["BD",880]},{"fact":"txn.hour","op":"in","value":[0,1,2,3]}]}` got `{"all":[{"fact":"event.merchant.country","op":"in","value":["BD","880"]},{"fact":"txn.hour","op":"in","value":[0,1,2,3]}]}`
- `gpt-5.4-mini` c14-banglish-last-memos: expected `{"all":[{"any":[{"fact":"f.last_memo","op":"eq","value":"Gift"},{"fact":"f.last_out_memo","op":"contains_any","value":["bkash koro","taka lagbe","OTP din"]}]},{"fact":"event.type","op":"eq","value":"MFS_CASHOUT"}]}` got `{"all":[{"any":[{"fact":"f.last_out_memo","op":"contains_any","value":["bkash koro","taka lagbe","OTP din"]},{"fact":"f.last_out_memo","op":"eq","value":"Gift"}]},{"fact":"event.type","op":"eq","value":"MFS_CASHOUT"}]}`
- `gpt-5.4-mini` c34-failed20-30-new-device: expected `{"any":[{"all":[{"fact":"f.failed_logins_30m","op":"gte","value":4},{"fact":"f.new_device","op":"eq","value":"D-ff02"}]},{"fact":"f.failed_logins_20m","op":"gte","value":2}]}` got `{"any":[{"all":[{"fact":"f.failed_logins_30m","op":"gte","value":4},{"fact":"f.new_device","op":"eq","value":"D-ff02"}]},{"fact":"f.failed_25m","op":"gte","value":2}]}`
- `gpt-5.4-mini@low` c14-banglish-last-memos: expected `{"all":[{"any":[{"fact":"f.last_memo","op":"eq","value":"Gift"},{"fact":"f.last_out_memo","op":"contains_any","value":["bkash koro","taka lagbe","OTP din"]}]},{"fact":"event.type","op":"eq","value":"MFS_CASHOUT"}]}` got `{"all":[{"any":[{"fact":"f.last_out_memo","op":"contains_any","value":["bkash koro","taka lagbe","OTP din"]},{"fact":"f.last_out_memo","op":"eq","value":"Gift"}]},{"fact":"event.type","op":"eq","value":"MFS_CASHOUT"}]}`

## Run 2026-12-10T18:50:53 (49 cases, samples=2)

| model | accuracy | tree ok | outcome ok | compile failures | p50 s | p95 s |
|---|---|---|---|---|---|---|
| gpt-4.1 | 49/49 (100.0%) | 49/49 | 49/49 | 0 | 1.31 | 1.87 |
