import { AlertCircle, Inbox, LoaderCircle } from 'lucide-react'
import { useEffect, useRef, type ComponentProps, type ReactNode } from 'react'

export function PageHeader({ title, description, action }: { title: string; description: string; action?: ReactNode }) {
  return <div className="page-header"><div><h1>{title}</h1><p>{description}</p></div>{action}</div>
}

const badgeStyles = {
  neutral: 'badge-neutral',
  success: 'badge-success',
  warning: 'badge-warning',
  danger: 'badge-danger',
}

export function Badge({ tone = 'neutral', children }: {
  tone?: keyof typeof badgeStyles
  children: ReactNode
}) {
  return <span className={`badge ${badgeStyles[tone]}`}>{children}</span>
}

export function Button({ className = '', type = 'button', ...props }: ComponentProps<'button'>) {
  return <button type={type} className={`button ${className}`} {...props} />
}

export function Field({ label, id, ...props }: ComponentProps<'input'> & { label: string; id: string }) {
  return <label className="field" htmlFor={id}>{label}<input id={id} {...props} /></label>
}

export function SectionCard({ title, children, id }: { title: string; children: ReactNode; id?: string }) {
  return <section className="card" id={id}><h2>{title}</h2>{children}</section>
}

export function MetricCard({ label, value, detail }: { label: string; value: ReactNode; detail?: string }) {
  return <div className="card metric"><p>{label}</p><strong>{value}</strong>{detail && <small>{detail}</small>}</div>
}

export function LoadingState({ message = 'Loading…' }: { message?: string }) {
  return <div className="state" role="status"><LoaderCircle aria-hidden size={20} />{message}</div>
}

export function EmptyState({ title, children }: { title: string; children: ReactNode }) {
  return <div className="state"><Inbox aria-hidden size={22} /><strong>{title}</strong><p>{children}</p></div>
}

export function ErrorState({ message, onRetry }: { message: string; onRetry?: () => void }) {
  return <div className="state" role="alert"><AlertCircle aria-hidden size={22} /><p>{message}</p>
    {onRetry && <Button onClick={onRetry}>Try again</Button>}
  </div>
}

export function DataTable<Row>({ caption, columns, rows, rowKey }: {
  caption: string
  columns: { title: string; render: (row: Row) => ReactNode }[]
  rows: Row[]
  rowKey: (row: Row) => string
}) {
  return <div className="table-wrap" role="region" aria-label={caption} tabIndex={0}><table>
    <caption className="sr-only">{caption}</caption>
    <thead><tr>{columns.map(column => <th key={column.title} scope="col">{column.title}</th>)}</tr></thead>
    <tbody>{rows.map(row => <tr key={rowKey(row)}>
      {columns.map(column => <td key={column.title}>{column.render(row)}</td>)}
    </tr>)}</tbody>
  </table></div>
}

export function ConfirmationDialog({ open, title, children, onCancel, onConfirm }: {
  open: boolean; title: string; children: ReactNode; onCancel: () => void; onConfirm: () => void
}) {
  const dialog = useRef<HTMLDialogElement>(null)
  useEffect(() => {
    const element = dialog.current
    if (open) element?.showModal()
    else element?.close()
  }, [open])
  return <dialog ref={dialog} aria-label={title} onCancel={event => { event.preventDefault(); onCancel() }}>
    <h2>{title}</h2>{children}
    <div className="dialog-actions"><Button onClick={onCancel} autoFocus>Cancel</Button>
      <Button className="primary" onClick={onConfirm}>Confirm</Button></div>
  </dialog>
}
