type Listener = (pending: boolean) => void;

let pendingCount = 0;
const listeners = new Set<Listener>();

function publish() {
  const pending = pendingCount > 0;
  listeners.forEach((listener) => listener(pending));
}

export function isPending(): boolean {
  return pendingCount > 0;
}

export function subscribePending(listener: Listener): () => void {
  listeners.add(listener);
  listener(isPending());
  return () => listeners.delete(listener);
}

export function beginPending(): () => void {
  const wasPending = pendingCount > 0;
  pendingCount += 1;
  if (!wasPending) publish();
  let completed = false;
  return () => {
    if (completed) return;
    completed = true;
    pendingCount = Math.max(0, pendingCount - 1);
    if (pendingCount === 0) publish();
  };
}

export async function trackPending<T>(promise: Promise<T>): Promise<T> {
  const complete = beginPending();
  try {
    return await promise;
  } finally {
    complete();
  }
}
