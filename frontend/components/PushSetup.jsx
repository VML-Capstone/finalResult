'use client';
import { useEffect, useState } from 'react';
import { useAuth } from '@/context/AuthContext';

const VAPID_PUBLIC_KEY = process.env.NEXT_PUBLIC_VAPID_PUBLIC_KEY;

function urlBase64ToUint8Array(base64String) {
  const padding = '='.repeat((4 - (base64String.length % 4)) % 4);
  const base64 = (base64String + padding).replace(/-/g, '+').replace(/_/g, '/');
  const raw = atob(base64);
  return Uint8Array.from([...raw].map((c) => c.charCodeAt(0)));
}

export default function PushSetup() {
  const { user } = useAuth();
  const [permission, setPermission] = useState('default');
  const [subscribed, setSubscribed] = useState(false);
  const [ready, setReady] = useState(false);
  const [error, setError] = useState(null);
  const [isHttp, setIsHttp] = useState(false);

  useEffect(() => {
    if (typeof window === 'undefined') return;
    if (!window.isSecureContext) {
      setIsHttp(true);
      setReady(true);
      return;
    }
    if (!('serviceWorker' in navigator)) {
      setError('이 브라우저는 서비스 워커를 지원하지 않습니다.');
      setReady(true);
      return;
    }
    navigator.serviceWorker.register('/sw.js').catch((e) => {
      setError(`서비스 워커 등록 실패: ${e.message}`);
    });
    setPermission(Notification.permission);
    setReady(true);
  }, []);

  useEffect(() => {
    if (!user || !ready || Notification.permission !== 'granted') return;
    navigator.serviceWorker.ready.then((reg) =>
      reg.pushManager.getSubscription().then((sub) => setSubscribed(!!sub))
    );
  }, [user, ready, permission]);

  const subscribe = async () => {
    if (!user || !VAPID_PUBLIC_KEY) return;
    try {
      const perm = await Notification.requestPermission();
      setPermission(perm);
      if (perm !== 'granted') return;

      const reg = await Promise.race([
        navigator.serviceWorker.ready,
        new Promise((_, reject) => setTimeout(() => reject(new Error('서비스 워커 타임아웃')), 5000)),
      ]);
      const sub = await reg.pushManager.subscribe({
        userVisibleOnly: true,
        applicationServerKey: urlBase64ToUint8Array(VAPID_PUBLIC_KEY),
      });

      const json = sub.toJSON();
      await fetch('/api/push/subscribe', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          nurse_id: user.id,
          endpoint: json.endpoint,
          p256dh: json.keys.p256dh,
          auth: json.keys.auth,
        }),
      });
      setSubscribed(true);
    } catch (e) {
      setError(`구독 실패: ${e.message}`);
    }
  };

  const unsubscribe = async () => {
    const reg = await navigator.serviceWorker.ready;
    const sub = await reg.pushManager.getSubscription();
    if (!sub) return;
    await fetch('/api/push/unsubscribe', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ endpoint: sub.endpoint }),
    });
    await sub.unsubscribe();
    setSubscribed(false);
  };

  if (!ready || !user || isHttp) return null;

  if (error) {
    return (
      <div style={styles.banner('#eff6ff', '#93c5fd')}>
        <span style={{ color: '#1d4ed8', fontSize: '0.82rem' }}>ℹ️ {error}</span>
      </div>
    );
  }

  if (!('Notification' in window)) return null;

  if (permission === 'denied') {
    return (
      <div style={styles.banner('#fef2f2', '#fca5a5')}>
        <span style={{ color: '#dc2626', fontSize: '0.82rem' }}>
          🔕 브라우저 알림이 차단됨 — 브라우저 설정에서 허용해 주세요.
        </span>
      </div>
    );
  }

  if (subscribed) {
    return (
      <div style={styles.banner('#f0fdf4', '#86efac')}>
        <span style={{ color: '#15803d', fontSize: '0.82rem' }}>🔔 낙상 알림 수신 중</span>
        <button onClick={unsubscribe} style={styles.smallBtn('#fee2e2', '#dc2626')}>해제</button>
      </div>
    );
  }

  return (
    <div style={styles.card}>
      <p style={{ margin: '0 0 6px', fontWeight: '700', color: '#0f172a', fontSize: '0.92rem' }}>
        🔔 낙상 알림 받기
      </p>
      <p style={{ margin: '0 0 12px', color: '#64748b', fontSize: '0.82rem', lineHeight: 1.5 }}>
        낙상 감지 시 이 기기로 즉시 알림을 보내드립니다.
      </p>
      <button onClick={subscribe} style={styles.primaryBtn}>알림 허용</button>
    </div>
  );
}

const styles = {
  card: {
    position: 'fixed', bottom: '24px', right: '24px',
    background: '#fff', border: '1px solid #e2e8f0',
    borderRadius: '16px', padding: '18px 22px',
    boxShadow: '0 8px 24px rgba(0,0,0,0.12)',
    zIndex: 1000, maxWidth: '300px',
  },
  banner: (bg, border) => ({
    position: 'fixed', bottom: '24px', right: '24px',
    background: bg, border: `1px solid ${border}`,
    borderRadius: '12px', padding: '10px 16px',
    display: 'flex', alignItems: 'center', gap: '10px',
    zIndex: 1000,
  }),
  primaryBtn: {
    width: '100%', padding: '10px', borderRadius: '10px',
    backgroundColor: '#3b82f6', color: '#fff',
    border: 'none', cursor: 'pointer',
    fontWeight: '700', fontSize: '0.88rem',
  },
  smallBtn: (bg, color) => ({
    padding: '4px 10px', borderRadius: '8px',
    backgroundColor: bg, color, border: 'none',
    cursor: 'pointer', fontWeight: '600', fontSize: '0.78rem',
  }),
};
