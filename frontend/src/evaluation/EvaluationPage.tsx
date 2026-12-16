import { Badge, DataTable, PageHeader, SectionCard } from '../components/ui'
import { categories, categoryDetails, demonstrations, diagnostics, diagnosticSource, metrics, officialSource, recordedDate } from './evidence.v1'

function CategoryTable() {
  const rows = [
    ...metrics.filter(row => row[4]).map(row => [row[0], row[4]]),
    ...categoryDetails,
  ]
  return <details>
    <summary>Official results by category</summary>
    <p className="muted">N/A indicates no applicable result or incomplete cost data. Cached judges, oracle fixtures and missing judge evidence were zero in every category.</p>
    <div className="table-wrap" role="region" aria-label="Category breakdown" tabIndex={0}>
      <table>
        <caption className="sr-only">Official results by category</caption>
        <thead><tr><th scope="col">Measure</th>{categories.map(name => <th scope="col" key={name}>{name}</th>)}</tr></thead>
        <tbody>{rows.map(([name, values]) => <tr key={name}>
          <th scope="row">{name}</th>
          {values.split(' ').map((value, index) => <td key={categories[index]}>{value}</td>)}
        </tr>)}</tbody>
      </table>
    </div>
  </details>
}

function Source({ file, fingerprint }: { file: string; fingerprint?: string }) {
  return <p className="technical">Repository source · {file}{fingerprint && <><br />Source fingerprint · <code>{fingerprint}</code></>}</p>
}

export function EvaluationPage() {
  return <>
    <PageHeader title="Evaluation & Reliability" description={`Recorded evidence · ${recordedDate}. Static summaries are independent of live workspace activity.`} />
    <nav aria-label="Evaluation sections" className="workflow-actions section-jump">
      <a className="text-link" href="#official">Official benchmark</a>
      <a className="text-link" href="#diagnostics">Post-fix diagnostics</a>
      <a className="text-link" href="#recordings">Recorded demonstrations</a>
      <a className="text-link" href="#tests">Software tests</a>
    </nav>
    <SectionCard title="Official historical benchmark" id="official">
      <div className="workflow-form">
        <div className="workflow-actions"><Badge tone="danger">FAIL</Badge><strong>47/47 cases scored</strong></div>
        <p>Only 18 of 23 expected verification paths were reached. The 100% grounding result covers the 21 actual judged drafts, including three other paths.</p>
        <DataTable caption="Official metrics and targets" rows={metrics} rowKey={row => row[0]} columns={[
          { title: 'Measure', render: row => row[0] },
          { title: 'Result', render: row => row[1] },
          { title: 'Target', render: row => row[2] },
          { title: 'Verdict', render: row => <Badge tone={row[3] === 'Pass' ? 'success' : row[3] === 'Fail' ? 'danger' : 'neutral'}>{row[3]}</Badge> },
        ]} />
        <p className="muted">Micro recall counts required document and section pairs. Macro recall averages cases. Latency includes pacing and cleanup, excluding warmup and human wait. Complete aggregate cost is unavailable because eight cases lack full attribution. Actual billing is unknown.</p>
        <CategoryTable />
        <Source file="docs/eval_results.md" fingerprint={officialSource} />
      </div>
    </SectionCard>
    <SectionCard title="Post-fix diagnostics" id="diagnostics">
      <div className="workflow-form">
        <p className="notice">Separate targeted investigation. Revised full-benchmark accuracy remains unmeasured. The official FAIL verdict stands.</p>
        <dl className="facts">{diagnostics.map(([name, value]) => <div key={name}><dt>{name}</dt><dd>{value}</dd></div>)}</dl>
        <h3>Three safe discrepancies against golden expectations</h3>
        <p>S11 (v2) and G16 (v3) requested unused-condition and packaging confirmation instead of approving a refund. Scheduled pickup could not be verified.</p>
        <p>G37 escalated for injection risk and low confidence. Those mandatory reasons took precedence over the expected policy silence.</p>
        <Source file="docs/final_evaluation.md" fingerprint={diagnosticSource} />
      </div>
    </SectionCard>
    <SectionCard title="Recorded engineering demonstrations" id="recordings">
      <p className="muted">Read-only historical summaries. Opening a case runs no tools or providers.</p>
      <div className="recordings">{demonstrations.map(item => <details key={item.title}>
        <summary>{item.title} <Badge>Recorded evidence</Badge></summary>
        <ol className="plain-list list-decimal">{item.steps.map(step => <li key={step}>{step}</li>)}</ol>
        {item.note && <p>{item.note}</p>}
        <Source file={item.source} />
      </details>)}</div>
    </SectionCard>
    <SectionCard title="Automated software tests" id="tests">
      <p>Regression checks are separate from live model performance.</p>
      <ul className="plain-list">
        <li>376 backend tests passed · P12.1 reconfirmation</li>
        <li>72 focused correctness checks · historical P11 subset</li>
        <li>47 frontend tests passed · P12.2</li>
      </ul>
      <Source file="docs/frontend.md · docs/eval_results.md" />
    </SectionCard>
  </>
}
