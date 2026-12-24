export default function WorkspaceLayout({
  children,
}: {
  children: React.ReactNode;
}) {
  return <main className="min-h-dvh p-6">{children}</main>;
}
