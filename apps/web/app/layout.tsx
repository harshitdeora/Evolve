import type { Metadata } from 'next';
import './globals.css';

export const metadata: Metadata = {
  title: 'EVOLVE — Software that evolves',
  description: 'An engineering laboratory for continuous software evolution.',
};

export default function RootLayout({ children }: Readonly<{ children: React.ReactNode }>) {
  return <html lang="en"><body>{children}</body></html>;
}
