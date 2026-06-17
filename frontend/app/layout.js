import "./globals.css";
import Sidebar from "@/components/Sidebar";
import PushSetup from "@/components/PushSetup";
import FallPollingAlert from "@/components/FallPollingAlert";
import { AuthProvider } from "@/context/AuthContext";
import AuthGuard from "@/components/AuthGuard";

export const metadata = {
  title: "늘봄 - 스마트 요양병원 시스템",
  description: "24시간 스마트 안전 모니터링",
};

export default function RootLayout({ children }) {
  return (
    <html lang="ko">
      <head>
        <link rel="manifest" href="/manifest.json" />
      </head>
      <body>
        <AuthProvider>
          <AuthGuard>
            <Sidebar />
            {children}
            <PushSetup />
            <FallPollingAlert />
          </AuthGuard>
        </AuthProvider>
      </body>
    </html>
  );
}
