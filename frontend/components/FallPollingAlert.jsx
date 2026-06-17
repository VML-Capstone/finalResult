'use client';
import { useEffect, useRef, useState } from 'react';
import { useAuth } from '@/context/AuthContext';
import { supabase } from '@/utils/supabase';

const PIPELINE_BASE = 'http://10.50.119.22:5001';

export default function FallPollingAlert() {
  const { user } = useAuth();
  const [alerts, setAlerts] = useState([]);
  const [videoModal, setVideoModal] = useState(null); // { url, title }
  const [loadingKey, setLoadingKey] = useState(null);
  const [noClipKey, setNoClipKey] = useState(null);
  const lastCheckRef = useRef(null);

  useEffect(() => {
    if (typeof window === 'undefined') return;
    if (window.isSecureContext) return;
    if (!user) return;

    lastCheckRef.current = new Date().toISOString();

    const poll = async () => {
      const { data } = await supabase
        .from('danger_detections')
        .select('id, fall_time, camera_no, patients(name)')
        .gt('fall_time', lastCheckRef.current)
        .order('fall_time', { ascending: false });

      if (data && data.length > 0) {
        lastCheckRef.current = data[0].fall_time;
        const now = Date.now();
        setAlerts(prev => [
          ...data.map(d => ({
            key: d.id,
            patientName: d.patients?.name || null,
            cameraNo: d.camera_no,
            fallTime: d.fall_time,
            expiresAt: now + 30000,
          })),
          ...prev,
        ]);
      }
    };

    const interval = setInterval(poll, 5000);
    return () => clearInterval(interval);
  }, [user]);

  useEffect(() => {
    if (alerts.length === 0) return;
    const timer = setTimeout(() => {
      const now = Date.now();
      setAlerts(prev => prev.filter(a => a.expiresAt > now));
    }, 1000);
    return () => clearTimeout(timer);
  }, [alerts]);

  const dismiss = (key) => setAlerts(prev => prev.filter(a => a.key !== key));

  const openVideo = async (a) => {
    setLoadingKey(a.key);
    try {
      const res = await fetch(`${PIPELINE_BASE}/api/clips`);
      const data = await res.json();
      const clips = data.clips || [];
      const t = new Date(a.fallTime).getTime();
      const clip = clips.find(
        c => c.fall_time && Math.abs(new Date(c.fall_time).getTime() - t) < 15000
      );
      if (clip) {
        const title = `CAM_${String(a.cameraNo).padStart(2, '0')} · ${new Date(a.fallTime).toLocaleString('ko-KR')}`;
        setVideoModal({ url: `${PIPELINE_BASE}${clip.video_url}`, title });
      } else {
        setNoClipKey(a.key);
        setTimeout(() => setNoClipKey(null), 2500);
      }
    } catch {
      setNoClipKey(a.key);
      setTimeout(() => setNoClipKey(null), 2500);
    } finally {
      setLoadingKey(null);
    }
  };

  if (alerts.length === 0 && !videoModal) return null;

  return (
    <>
      {/* 영상 모달 */}
      {videoModal && (
        <div onClick={() => setVideoModal(null)} style={styles.modalOverlay}>
          <div onClick={e => e.stopPropagation()} style={styles.modalBox}>
            <div style={styles.modalHeader}>
              <span style={styles.modalTitle}>{videoModal.title}</span>
              <button onClick={() => setVideoModal(null)} style={styles.modalClose}>✕</button>
            </div>
            <video
              src={videoModal.url}
              controls
              autoPlay
              style={{ width: '100%', display: 'block', maxHeight: '70vh' }}
            />
          </div>
        </div>
      )}

      {/* 알림 토스트 */}
      {alerts.length > 0 && (
        <div style={styles.container}>
          {alerts.map(a => (
            <div
              key={a.key}
              onClick={() => openVideo(a)}
              style={{ ...styles.toast, cursor: 'pointer' }}
              title="클릭하여 영상 보기"
            >
              <div style={styles.iconWrap}>
                <span style={{ fontSize: '1.4rem' }}>🚨</span>
              </div>
              <div style={styles.body}>
                <div style={styles.title}>낙상 감지!</div>
                <div style={styles.detail}>
                  {a.patientName
                    ? <strong>{a.patientName}</strong>
                    : <span style={{ color: '#fca5a5' }}>미식별 환자</span>
                  }
                  {' · '}CAM_{String(a.cameraNo).padStart(2, '0')}
                </div>
                <div style={styles.time}>
                  {new Date(a.fallTime).toLocaleTimeString('ko-KR')}
                </div>
                {loadingKey === a.key && (
                  <div style={styles.hint}>영상 불러오는 중...</div>
                )}
                {noClipKey === a.key && (
                  <div style={{ ...styles.hint, color: '#fca5a5' }}>영상이 아직 준비되지 않았습니다</div>
                )}
                {loadingKey !== a.key && noClipKey !== a.key && (
                  <div style={styles.hint}>▶ 탭하여 영상 보기</div>
                )}
              </div>
              <button
                onClick={e => { e.stopPropagation(); dismiss(a.key); }}
                style={styles.closeBtn}
              >✕</button>
            </div>
          ))}
        </div>
      )}
    </>
  );
}

const styles = {
  container: {
    position: 'fixed',
    top: '24px',
    right: '24px',
    zIndex: 1100,
    display: 'flex',
    flexDirection: 'column',
    gap: '10px',
    maxWidth: '320px',
    width: 'calc(100vw - 48px)',
  },
  toast: {
    display: 'flex',
    alignItems: 'flex-start',
    gap: '12px',
    backgroundColor: '#7f1d1d',
    border: '1px solid #dc2626',
    borderRadius: '14px',
    padding: '14px 16px',
    boxShadow: '0 8px 24px rgba(220,38,38,0.35)',
    animation: 'slideIn 0.25s ease',
  },
  iconWrap: {
    flexShrink: 0,
    paddingTop: '2px',
  },
  body: {
    flex: 1,
    minWidth: 0,
  },
  title: {
    fontWeight: '800',
    fontSize: '0.95rem',
    color: '#fef2f2',
    marginBottom: '2px',
  },
  detail: {
    fontSize: '0.88rem',
    color: '#fecaca',
    marginBottom: '2px',
  },
  time: {
    fontSize: '0.78rem',
    color: '#fca5a5',
  },
  hint: {
    fontSize: '0.72rem',
    color: '#fda4af',
    marginTop: '4px',
  },
  closeBtn: {
    flexShrink: 0,
    background: 'none',
    border: 'none',
    color: '#fca5a5',
    cursor: 'pointer',
    fontSize: '0.85rem',
    padding: '0',
    lineHeight: 1,
    marginTop: '2px',
  },
  modalOverlay: {
    position: 'fixed',
    inset: 0,
    zIndex: 9999,
    backgroundColor: 'rgba(0,0,0,0.8)',
    display: 'flex',
    alignItems: 'center',
    justifyContent: 'center',
    padding: '16px',
  },
  modalBox: {
    background: '#1e293b',
    borderRadius: '16px',
    width: '100%',
    maxWidth: '860px',
    overflow: 'hidden',
    boxShadow: '0 24px 60px rgba(0,0,0,0.6)',
  },
  modalHeader: {
    display: 'flex',
    justifyContent: 'space-between',
    alignItems: 'center',
    padding: '14px 20px',
    borderBottom: '1px solid #334155',
  },
  modalTitle: {
    color: '#e2e8f0',
    fontSize: '0.9rem',
    fontWeight: '600',
  },
  modalClose: {
    background: 'none',
    border: 'none',
    cursor: 'pointer',
    color: '#94a3b8',
    fontSize: '1.1rem',
    lineHeight: 1,
  },
};
