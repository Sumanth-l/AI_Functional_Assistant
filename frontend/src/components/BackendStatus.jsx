import { CheckCircle2, CircleHelp, LoaderCircle, XCircle } from 'lucide-react';

const states = {
  connected: { label: 'Connected', Icon: CheckCircle2 },
  disconnected: { label: 'Disconnected', Icon: XCircle },
  connecting: { label: 'Connecting', Icon: LoaderCircle },
};

export default function BackendStatus({ status }) {
  const current = states[status] || { label: 'Unknown', Icon: CircleHelp };
  const { Icon } = current;
  return (
    <span className={`status-pill status-${status || 'unknown'}`} role="status" aria-live="polite">
      <Icon size={16} className={status === 'connecting' ? 'spin' : ''} aria-hidden="true" />
      {current.label}
    </span>
  );
}
