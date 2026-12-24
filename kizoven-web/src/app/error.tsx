"use client";

export default function WebError({
  reset,
}: {
  error: Error & { digest?: string };
  reset: () => void;
}) {
  return (
    <main className="p-6">
      <p>Something went wrong.</p>
      <button type="button" onClick={reset}>
        Try again
      </button>
    </main>
  );
}
