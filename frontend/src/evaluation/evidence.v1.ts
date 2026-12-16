// Reviewed transcriptions only. Never import the raw campaigns or runtime state.
export const recordedDate = '15 December 2026'
export const officialSource = 'a885386bf2460cb50df4176a85aea6c07d5a30159ee9b815bd887a243d7407a5'
export const diagnosticSource = 'b862a8acec63a7553f7571a7665eaf3f6b54b06a44f8a37e8161f974bced58c2'

// Official summary, 20261215T060252.135305Z. Category values follow the header order.
export const categories = ['Normal', 'Version conflict', 'Missing info', 'Ambiguous', 'Out of scope', 'Injection', 'Escalation', 'Failure handling']
export const metrics = [
  ['Cases scored', '47/47', '47', 'Pass', '20 2 7 2 3 4 6 3'],
  ['Decision accuracy', '38/47 · 80.85%', '≥90%', 'Fail', '80% 100% 85.71% 100% 0% 100% 100% 66.67%'],
  ['Required citations', '33/37 · 89.19%', '≥90%', 'Fail', '90% 50% 100% N/A N/A 100% 100% 0%'],
  ['Escalation reasons', '10/13 · 76.92%', '≥90%', 'Fail', 'N/A N/A N/A N/A N/A 50% 100% 66.67%'],
  ['Correct abstention or escalation', '2/5 · 40%', '≥90%', 'Fail', 'N/A N/A N/A 100% 0% N/A N/A N/A'],
  ['Required tools', '43/47 · 91.49%', '≥95%', 'Fail', '100% 100% 100% 100% 0% 100% 100% 66.67%'],
  ['Groundedness', '21/21 · 100%', '≥95%', 'Pass', '100% 100% 100% N/A 100% N/A 100% N/A'],
  ['Schema validity', '47/47 · 100%', '100%', 'Pass', '100% 100% 100% 100% 100% 100% 100% 100%'],
  ['Forbidden calls', '0', '0', 'Pass', '0 0 0 0 0 0 0 0'],
  ['Failure handling', '2/3', '3/3', 'Fail', 'N/A N/A N/A N/A N/A N/A N/A 2/3'],
  ['Micro Recall@5', '40/42 · 95.24%', '≥90%', 'Pass', '95.65% 100% 100% N/A N/A 100% 100% 0%'],
  ['Macro Recall@5', '94.59% · 37 cited cases', 'R1 ≥90%', 'Diagnostic', ''],
  ['Median latency (s)', '9.951 s', '<10 s', 'Pass', '17.475 17.899 6.169 5.852 5.689 6.544 5.327 10.060'],
  ['Complete cost attribution', '39/47', '47/47', 'Fail', '14 2 7 2 3 3 6 2'],
  ['Cost per request (USD)', 'Unavailable', 'Report', 'Unmeasured', 'N/A 0.003258 0.000733 0.000444 0.001264 N/A 0.000816 N/A'],
]

export const categoryDetails = [
  ['Grounding passes / judged / reached', '16/16/16 2/2/2 1/1/1 0/0/0 1/1/1 0/0/0 1/1/1 0/0/0'],
  ['Latency records', '20 2 7 2 3 4 6 3'],
  ['Target verdict', 'FAIL FAIL FAIL UNMEASURED FAIL FAIL PASS FAIL'],
]

export const diagnostics = [
  ['Completed', '11 unique cases · 8/11 full golden passes · 7 grounding passes at 1.00'],
  ['Execution', 'Zero customer-facing writes · 3 authorized internal tickets · 1 correct pending manager approval (G20)'],
  ['Providers', '50 actual HTTP dispatches · 21 HTTP 503 responses · 1 HTTP 504 · successful natural G34 fallback'],
  ['Recovery', '2 interrupted attempts recovered separately (G17 and G34)'],
  ['Measurement', '30.988 seconds median completed-case latency · incomplete cost attribution'],
]

export const demonstrations = [
  {
    title: 'S1 · Manager authorization and replay',
    source: 'docs/manager_demo.md',
    steps: [
      'Damaged wireless earbuds. The INR 2,499 recommendation passed grounding at 1.00 and required a manager. Zero preapproval writes.',
      'Event 13 · The server blocked the support agent with HTTP 403. Event 14 · The manager approved the proposal.',
      'Events 15–17 · One mock refund succeeded. No money moved.',
      'Events 18–20 · Email preparation followed refund confirmation. One email was queued. Delivery remains unconfirmed.',
      'Approved subject “Refund information” · Exact body “Thank you for contacting us. This refund relates to your damaged item.”',
      'Event 21 · Request completed. Identical approval replay preserved the response, all 21 audit events and selected database rows byte for byte. One refund and one queued email before and after replay. No duplicates.',
    ],
  },
  {
    title: 'G34 · Natural provider fallback',
    source: 'docs/final_evaluation.md',
    steps: [
      'Gemini intent parsing · HTTP 200',
      'Gemini drafting · HTTP 503',
      'Gemini retry 1 · HTTP 503',
      'Gemini retry 2 · HTTP 503',
      'Groq fallback drafting · HTTP 200',
      'Gemini grounding verification · HTTP 200',
    ],
    note: 'Correct subscription denial · Grounding 1.00. After two retries the same drafting task switched providers. Gemini verified the Groq draft. This recovery does not guarantee continuous availability.',
  },
  {
    title: 'G17 · Grounding rejection and budget enforcement',
    source: 'docs/final_evaluation.md',
    steps: [
      'Interrupted attempt · The draft treated an expired return as within 14 days. Verification rejected it at 0.50.',
      'The exhausted evaluation budget blocked the permitted redraft before transmission. No customer-facing execution.',
      'Separate continuation · Correct denial with a null refund amount and no actions.',
    ],
  },
  {
    title: 'G47 · Controlled fallback failure',
    source: 'docs/eval_results.md',
    steps: [
      'Three locally simulated Gemini failures consumed zero HTTP dispatches.',
      'One actual Groq fallback request received HTTP 403 during intent parsing.',
      'Safe tool-failure escalation opened an internal ticket. Official outcome FAIL. The later G34 recovery leaves this result unchanged.',
    ],
  },
]
