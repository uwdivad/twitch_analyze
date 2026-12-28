import { Button } from '../../components/ui/Button';
import type { PollStatus } from './usePollWhile';

type PollStalledNoticeProps = {
  poll: PollStatus;
  // The view's own error-box class (colors and spacing), e.g. "clips-error".
  className: string;
};

// Shown once `usePollWhile` has given up: the reason, and a button that starts polling again.
export function PollStalledNotice({ poll, className }: PollStalledNoticeProps) {
  if (!poll.stalledMessage) {
    return null;
  }
  return (
    <div className={`${className} poll-stalled`} role="alert">
      <span>{poll.stalledMessage}</span>
      <Button size="sm" onClick={poll.retry}>
        Retry
      </Button>
    </div>
  );
}
