/** Every route fades up in 240 ms (CSS only, so the page is interactive at once). */
export default function Template({ children }: { children: React.ReactNode }) {
  return <div className="page-enter">{children}</div>;
}
