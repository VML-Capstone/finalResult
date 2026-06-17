"use client";
import { useState, useEffect, useMemo } from 'react';
import { Search, Video, RotateCcw, X } from 'lucide-react';
import { supabase } from '@/utils/supabase';
import { useAuth } from '@/context/AuthContext';
import {
  BarChart, Bar, XAxis, YAxis, CartesianGrid,
  Tooltip, ResponsiveContainer,
} from 'recharts';

const PAGE_SIZE = 10;
const PIPELINE_BASE = "http://10.50.119.22:5001";

const STATUS_STYLE = {
  '미확인':   { bg: '#fef9c3', color: '#854d0e', border: '#fde047' },
  '확인중':   { bg: '#e0e7ff', color: '#4338ca', border: '#c7d2fe' },
  '조치완료': { bg: '#dcfce7', color: '#15803d', border: '#86efac' },
};

function StatusButtons({ log, onUpdate }) {
  const [loading, setLoading] = useState(false);
  const status = log.status || '미확인';

  const update = async (newStatus) => {
    if (loading) return;
    setLoading(true);
    try {
      const { error } = await supabase
        .from('danger_detections')
        .update({ status: newStatus })
        .eq('id', log.id);

      if (error) {
        console.error('상태 업데이트 실패:', error);
        alert('상태 업데이트 실패: ' + error.message);
      } else {
        onUpdate(log.id, newStatus);

        // 조치완료 처리 시 미처리 이벤트가 없으면 환자 상태 → '관찰'
        if (newStatus === '조치완료' && log.patient_id) {
          const { data: pending } = await supabase
            .from('danger_detections')
            .select('id')
            .eq('patient_id', log.patient_id)
            .in('status', ['미확인', '확인중'])
            .neq('id', log.id);

          if (!pending || pending.length === 0) {
            await supabase
              .from('patients')
              .update({ status: '관찰' })
              .eq('id', log.patient_id)
              .eq('status', '위험');
          }
        }
      }
    } catch (err) {
      console.error('오류 발생:', err);
    } finally {
      setLoading(false);
    }
  };

  const s = STATUS_STYLE[status] || STATUS_STYLE['미확인'];
  const btnBase = {
    display: 'inline-flex', alignItems: 'center', gap: '4px',
    padding: '4px 9px', borderRadius: '6px', border: 'none',
    fontSize: '0.78rem', fontWeight: '700',
    cursor: loading ? 'not-allowed' : 'pointer', opacity: loading ? 0.6 : 1,
  };

  if (status === '미확인') {
    return (
      <div style={{ display: 'flex', gap: '5px', flexWrap: 'wrap' }}>
        <span style={{ padding: '3px 9px', borderRadius: '20px', fontSize: '0.78rem', fontWeight: '700', backgroundColor: s.bg, color: s.color, border: `1px solid ${s.border}` }}>
          미확인
        </span>
        <button onClick={() => update('확인중')} style={{ ...btnBase, backgroundColor: '#e0e7ff', color: '#4338ca' }}>
          확인 시작
        </button>
        <button onClick={() => update('조치완료')} style={{ ...btnBase, backgroundColor: '#dcfce7', color: '#15803d' }}>
          조치 완료
        </button>
      </div>
    );
  }

  if (status === '확인중') {
    return (
      <div style={{ display: 'flex', gap: '5px', alignItems: 'center', flexWrap: 'wrap' }}>
        <span style={{ padding: '3px 9px', borderRadius: '20px', fontSize: '0.78rem', fontWeight: '700', backgroundColor: s.bg, color: s.color, border: `1px solid ${s.border}` }}>
          확인중
        </span>
        <button onClick={() => update('조치완료')} style={{ ...btnBase, backgroundColor: '#dcfce7', color: '#15803d' }}>
          조치 완료
        </button>
        <button onClick={() => update('미확인')} style={{ ...btnBase, backgroundColor: '#f8fafc', color: '#94a3b8', padding: '3px 7px' }}>
          <RotateCcw size={10} />
        </button>
      </div>
    );
  }

  return (
    <div style={{ display: 'flex', gap: '5px', alignItems: 'center', flexWrap: 'wrap' }}>
      <span style={{ padding: '3px 9px', borderRadius: '20px', fontSize: '0.78rem', fontWeight: '700', backgroundColor: s.bg, color: s.color, border: `1px solid ${s.border}` }}>
        {status}
      </span>
      <button onClick={() => update('미확인')} style={{ ...btnBase, backgroundColor: '#f8fafc', color: '#94a3b8', padding: '3px 7px' }}>
        <RotateCcw size={10} />
      </button>
    </div>
  );
}

function last7DayKeys() {
  const keys = [];
  for (let i = 6; i >= 0; i--) {
    const d = new Date();
    d.setDate(d.getDate() - i);
    keys.push(`${d.getMonth() + 1}/${d.getDate()}`);
  }
  return keys;
}

function buildDayData(rows) {
  const counts = {};
  rows.forEach(r => {
    const d = new Date(r.fall_time);
    const key = `${d.getMonth() + 1}/${d.getDate()}`;
    counts[key] = (counts[key] || 0) + 1;
  });
  return last7DayKeys().map(key => ({ date: key, count: counts[key] || 0 }));
}

function buildHourData(rows) {
  const counts = Array(24).fill(0);
  rows.forEach(r => {
    counts[new Date(r.fall_time).getHours()]++;
  });
  return counts.map((count, h) => ({ hour: `${h}시`, count }));
}

export default function LogsPage() {
  const { user, loading: authLoading } = useAuth();

  if (!authLoading && !user) {
    return null;
  }

  const [logs, setLogs] = useState([]);
  const [graphData, setGraphData] = useState({ byDay: [], byHour: [] });
  const [loading, setLoading] = useState(true);
  const [clips, setClips] = useState([]);
  const [isMobile, setIsMobile] = useState(false);
  const [videoModal, setVideoModal] = useState(null); // { url, title }

  useEffect(() => {
    const check = () => setIsMobile(window.innerWidth <= 768);
    check();
    window.addEventListener('resize', check);
    return () => window.removeEventListener('resize', check);
  }, []);

  const [searchQuery, setSearchQuery] = useState('');
  const [statusFilter, setStatusFilter] = useState('전체');
  const [cameraFilter, setCameraFilter] = useState('전체');
  const [currentPage, setCurrentPage] = useState(1);

  const handleSearch       = (e) => { setSearchQuery(e.target.value); setCurrentPage(1); };
  const handleStatusFilter = (s)  => { setStatusFilter(s);            setCurrentPage(1); };
  const handleCameraFilter = (c)  => { setCameraFilter(c);            setCurrentPage(1); };

  const handleStatusUpdate = (logId, newStatus) => {
    setLogs(prev => prev.map(l => l.id === logId ? { ...l, status: newStatus } : l));
  };

  useEffect(() => {
    fetch(`${PIPELINE_BASE}/api/clips`)
      .then(r => r.json())
      .then(d => setClips(d.clips || []))
      .catch(() => {});
  }, []);

  useEffect(() => {
    const sevenDaysAgo = new Date();
    sevenDaysAgo.setDate(sevenDaysAgo.getDate() - 6);
    sevenDaysAgo.setHours(0, 0, 0, 0);

    Promise.all([
      supabase
        .from('danger_detections')
        .select('*, patients(name, status)')
        .order('fall_time', { ascending: false }),
      supabase
        .from('danger_detections')
        .select('fall_time')
        .gte('fall_time', sevenDaysAgo.toISOString()),
    ]).then(([tableRes, graphRes]) => {
      if (!tableRes.error) setLogs(tableRes.data || []);
      if (!graphRes.error) {
        const rows = graphRes.data || [];
        setGraphData({ byDay: buildDayData(rows), byHour: buildHourData(rows) });
      }
      setLoading(false);
    });
  }, []);

  const findClip = (logFallTime) => {
    if (!logFallTime || clips.length === 0) return null;
    const t = new Date(logFallTime).getTime();
    return clips.find(c => c.fall_time && Math.abs(new Date(c.fall_time).getTime() - t) < 15000) || null;
  };

  const cameraOptions = useMemo(() => {
    const nums = [...new Set(logs.map(l => l.camera_no))].sort((a, b) => a - b);
    return ['전체', ...nums.map(n => `CAM_${String(n).padStart(2, '0')}`)];
  }, [logs]);

  const filteredLogs = useMemo(() => {
    return logs.filter(log => {
      const name = log.patients?.name || '';
      const camLabel = `CAM_${String(log.camera_no).padStart(2, '0')}`;
      return (
        name.includes(searchQuery) &&
        (statusFilter === '전체' || (log.status || '미확인') === statusFilter) &&
        (cameraFilter === '전체' || camLabel === cameraFilter)
      );
    });
  }, [logs, searchQuery, statusFilter, cameraFilter]);

  const totalPages = Math.max(1, Math.ceil(filteredLogs.length / PAGE_SIZE));

  const paginatedLogs = useMemo(() => {
    const start = (currentPage - 1) * PAGE_SIZE;
    return filteredLogs.slice(start, start + PAGE_SIZE);
  }, [filteredLogs, currentPage]);

  const pageNumbers = Array.from({ length: totalPages }, (_, i) => i + 1)
    .filter(n => n === 1 || n === totalPages || Math.abs(n - currentPage) <= 2)
    .reduce((acc, n, idx, arr) => {
      if (idx > 0 && n - arr[idx - 1] > 1) acc.push('...');
      acc.push(n);
      return acc;
    }, []);

  const openVideo = (clip, log) => {
    const title = `CAM_${String(log.camera_no).padStart(2, '0')} · ${new Date(log.fall_time).toLocaleString('ko-KR')}`;
    setVideoModal({ url: `${PIPELINE_BASE}${clip.video_url}`, title });
  };

  return (
    <>
    {/* 비디오 모달 */}
    {videoModal && (
      <div
        onClick={() => setVideoModal(null)}
        style={{
          position: 'fixed', inset: 0, zIndex: 9999,
          backgroundColor: 'rgba(0,0,0,0.75)',
          display: 'flex', alignItems: 'center', justifyContent: 'center',
          padding: '16px',
        }}
      >
        <div
          onClick={(e) => e.stopPropagation()}
          style={{
            background: '#1e293b', borderRadius: '16px',
            width: '100%', maxWidth: '860px',
            overflow: 'hidden', boxShadow: '0 24px 60px rgba(0,0,0,0.5)',
          }}
        >
          <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', padding: '14px 20px' }}>
            <span style={{ color: '#e2e8f0', fontSize: '0.9rem', fontWeight: '600' }}>{videoModal.title}</span>
            <button
              onClick={() => setVideoModal(null)}
              style={{ background: 'none', border: 'none', cursor: 'pointer', color: '#94a3b8', display: 'flex', alignItems: 'center' }}
            >
              <X size={20} />
            </button>
          </div>
          <video
            src={videoModal.url}
            controls
            autoPlay
            style={{ width: '100%', display: 'block', maxHeight: '70vh', backgroundColor: '#000' }}
          />
        </div>
      </div>
    )}
    <div className="page-root" style={{ display: 'flex', flexDirection: 'column', backgroundColor: '#f5f7fa' }}>
      <main className="page-content-area">
        <h1 style={{ color: '#1e293b', marginBottom: '16px', fontSize: isMobile ? '1.5rem' : '2rem', fontWeight: 'bold' }}>
          낙상 감지 기록
        </h1>

        {/* 그래프 섹션 */}
        <div style={{ display: 'grid', gridTemplateColumns: isMobile ? '1fr' : '1fr 1fr', gap: '12px', marginBottom: '16px' }}>
          <div style={{ background: '#fff', borderRadius: '16px', border: '1px solid #e2e8f0', padding: '16px' }}>
            <h2 style={{ margin: '0 0 10px', fontSize: '0.9rem', fontWeight: '700', color: '#475569' }}>
              최근 7일 낙상 건수
            </h2>
            <ResponsiveContainer width="100%" height={isMobile ? 140 : 160}>
              <BarChart data={graphData.byDay} margin={{ top: 4, right: 8, left: -20, bottom: 0 }}>
                <CartesianGrid strokeDasharray="3 3" stroke="#f1f5f9" />
                <XAxis dataKey="date" tick={{ fontSize: 11, fill: '#94a3b8' }} />
                <YAxis allowDecimals={false} tick={{ fontSize: 11, fill: '#94a3b8' }} />
                <Tooltip
                  contentStyle={{ borderRadius: '8px', border: '1px solid #e2e8f0', fontSize: '0.85rem' }}
                  formatter={(v) => [v, '낙상 건수']}
                />
                <Bar dataKey="count" fill="#3b82f6" radius={[4, 4, 0, 0]} />
              </BarChart>
            </ResponsiveContainer>
          </div>

          <div style={{ background: '#fff', borderRadius: '16px', border: '1px solid #e2e8f0', padding: '16px' }}>
            <h2 style={{ margin: '0 0 10px', fontSize: '0.9rem', fontWeight: '700', color: '#475569' }}>
              시간대별 낙상 분포 (최근 7일)
            </h2>
            <ResponsiveContainer width="100%" height={isMobile ? 140 : 160}>
              <BarChart data={graphData.byHour} margin={{ top: 4, right: 8, left: -20, bottom: 0 }}>
                <CartesianGrid strokeDasharray="3 3" stroke="#f1f5f9" />
                <XAxis dataKey="hour" interval={isMobile ? 5 : 3} tick={{ fontSize: 10, fill: '#94a3b8' }} />
                <YAxis allowDecimals={false} tick={{ fontSize: 11, fill: '#94a3b8' }} />
                <Tooltip
                  contentStyle={{ borderRadius: '8px', border: '1px solid #e2e8f0', fontSize: '0.85rem' }}
                  formatter={(v) => [v, '낙상 건수']}
                />
                <Bar dataKey="count" fill="#f59e0b" radius={[4, 4, 0, 0]} />
              </BarChart>
            </ResponsiveContainer>
          </div>
        </div>

        {/* 필터 바 */}
        <div style={{ display: 'flex', gap: '8px', marginBottom: '12px', flexWrap: 'wrap', alignItems: 'center' }}>
          <div style={{ position: 'relative', flex: '1', minWidth: '160px' }}>
            <Search size={16} style={{ position: 'absolute', left: '12px', top: '50%', transform: 'translateY(-50%)', color: '#94a3b8', pointerEvents: 'none' }} />
            <input
              value={searchQuery}
              onChange={handleSearch}
              placeholder="환자명 검색..."
              style={{
                width: '100%', padding: '9px 12px 9px 36px',
                border: '1px solid #e2e8f0', borderRadius: '8px',
                fontSize: '0.9rem', outline: 'none', backgroundColor: '#fff',
                color: '#1e293b', boxSizing: 'border-box',
              }}
            />
          </div>

          <select
            value={cameraFilter}
            onChange={(e) => handleCameraFilter(e.target.value)}
            style={{
              padding: '8px 10px', border: '1px solid #e2e8f0', borderRadius: '8px',
              fontSize: '0.9rem', outline: 'none', backgroundColor: '#fff',
              color: '#475569', cursor: 'pointer',
            }}
          >
            {cameraOptions.map(c => <option key={c} value={c}>{c}</option>)}
          </select>

          <span style={{ color: '#94a3b8', fontSize: '0.85rem', whiteSpace: 'nowrap' }}>
            총 {filteredLogs.length}건
          </span>
        </div>

        {/* 리스트 — 모바일: 카드, 데스크탑: 테이블 */}
        <div style={{ background: '#fff', border: '1px solid #e2e8f0', borderRadius: '16px', padding: isMobile ? '12px' : '24px', marginBottom: '12px' }}>
          {loading ? (
            <div style={{ color: '#64748b', textAlign: 'center', padding: '40px' }}>로그를 불러오는 중입니다...</div>
          ) : paginatedLogs.length === 0 ? (
            <div style={{ color: '#94a3b8', textAlign: 'center', padding: '50px', fontSize: '1rem' }}>검색 결과가 없습니다.</div>
          ) : isMobile ? (
            /* 모바일 카드 레이아웃 */
            <div style={{ display: 'flex', flexDirection: 'column', gap: '10px' }}>
              {paginatedLogs.map((log, idx) => {
                const clip = findClip(log.fall_time);
                const patientStatus = log.patients?.status;
                const patientStatusStyle = patientStatus === '위험'
                  ? { bg: '#fee2e2', color: '#ef4444', border: '#fca5a5' }
                  : patientStatus === '관찰'
                  ? { bg: '#fef3c7', color: '#f59e0b', border: '#fcd34d' }
                  : patientStatus === '안정'
                  ? { bg: '#dcfce7', color: '#10b981', border: '#6ee7b7' }
                  : null;
                return (
                  <div key={log.id || idx} style={{ border: '1px solid #e2e8f0', borderRadius: '12px', padding: '14px', backgroundColor: '#fafafa' }}>
                    <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'flex-start', marginBottom: '8px' }}>
                      <div style={{ display: 'flex', alignItems: 'center', gap: '8px', flexWrap: 'wrap' }}>
                        <span style={{ fontWeight: '700', color: '#0f172a', fontSize: '0.95rem' }}>
                          {log.patients?.name || <span style={{ color: '#94a3b8', fontStyle: 'italic' }}>미식별</span>}
                        </span>
                        <span style={{ fontSize: '0.8rem', color: '#64748b', fontWeight: '600' }}>
                          CAM_{String(log.camera_no).padStart(2, '0')}
                        </span>
                        {patientStatusStyle && (
                          <span style={{
                            padding: '2px 7px', borderRadius: '20px', fontSize: '0.75rem', fontWeight: '700',
                            backgroundColor: patientStatusStyle.bg, color: patientStatusStyle.color,
                            border: `1px solid ${patientStatusStyle.border}`,
                          }}>
                            {patientStatus}
                          </span>
                        )}
                      </div>
                      {clip && (
                        <button
                          onClick={() => openVideo(clip, log)}
                          style={{ display: 'inline-flex', alignItems: 'center', gap: '4px', color: '#2563eb', fontWeight: '600', fontSize: '0.82rem', background: 'none', border: 'none', cursor: 'pointer', padding: 0 }}
                        >
                          <Video size={13} />재생
                        </button>
                      )}
                    </div>
                    <div style={{ fontSize: '0.8rem', color: '#64748b', marginBottom: '8px' }}>
                      {new Date(log.fall_time).toLocaleString('ko-KR')}
                      <span style={{ marginLeft: '8px', color: '#cbd5e1' }}>#{log.id}</span>
                    </div>
                    <StatusButtons log={log} onUpdate={handleStatusUpdate} />
                  </div>
                );
              })}
            </div>
          ) : (
            /* 데스크탑 테이블 레이아웃 */
            <table style={{ width: '100%', borderCollapse: 'collapse', color: '#1e293b' }}>
              <thead>
                <tr style={{ borderBottom: '2px solid #e2e8f0', backgroundColor: '#f8fafc' }}>
                  <th style={{ padding: '14px 16px', textAlign: 'left', fontWeight: '700', color: '#475569', fontSize: '0.875rem' }}>ID</th>
                  <th style={{ padding: '14px 16px', textAlign: 'left', fontWeight: '700', color: '#475569', fontSize: '0.875rem' }}>카메라</th>
                  <th style={{ padding: '14px 16px', textAlign: 'left', fontWeight: '700', color: '#475569', fontSize: '0.875rem' }}>환자</th>
                  <th style={{ padding: '14px 16px', textAlign: 'left', fontWeight: '700', color: '#475569', fontSize: '0.875rem' }}>환자 상태</th>
                  <th style={{ padding: '14px 16px', textAlign: 'left', fontWeight: '700', color: '#475569', fontSize: '0.875rem' }}>낙상 감지 시간</th>
                  <th style={{ padding: '14px 16px', textAlign: 'left', fontWeight: '700', color: '#475569', fontSize: '0.875rem' }}>처리 상태</th>
                  <th style={{ padding: '14px 16px', textAlign: 'left', fontWeight: '700', color: '#475569', fontSize: '0.875rem' }}>영상</th>
                </tr>
              </thead>
              <tbody>
                {paginatedLogs.map((log, idx) => {
                  const patientStatus = log.patients?.status;
                  const patientStatusStyle = patientStatus === '위험'
                    ? { bg: '#fee2e2', color: '#ef4444', border: '#fca5a5' }
                    : patientStatus === '관찰'
                    ? { bg: '#fef3c7', color: '#f59e0b', border: '#fcd34d' }
                    : patientStatus === '안정'
                    ? { bg: '#dcfce7', color: '#10b981', border: '#6ee7b7' }
                    : null;
                  return (
                  <tr key={log.id || idx}
                    style={{ borderBottom: '1px solid #f1f5f9', transition: 'background 0.15s' }}
                    onMouseEnter={(e) => e.currentTarget.style.backgroundColor = '#f8fafc'}
                    onMouseLeave={(e) => e.currentTarget.style.backgroundColor = 'transparent'}
                  >
                    <td style={{ padding: '14px 16px', color: '#94a3b8', fontSize: '0.875rem' }}>{log.id}</td>
                    <td style={{ padding: '14px 16px', fontWeight: '600', color: '#0f172a' }}>
                      CAM_{String(log.camera_no).padStart(2, '0')}
                    </td>
                    <td style={{ padding: '14px 16px', color: '#1e293b' }}>
                      {log.patients?.name || <span style={{ color: '#94a3b8', fontStyle: 'italic' }}>미식별</span>}
                    </td>
                    <td style={{ padding: '14px 16px' }}>
                      {patientStatusStyle ? (
                        <span style={{
                          padding: '3px 9px', borderRadius: '20px', fontSize: '0.78rem', fontWeight: '700',
                          backgroundColor: patientStatusStyle.bg, color: patientStatusStyle.color,
                          border: `1px solid ${patientStatusStyle.border}`,
                        }}>
                          {patientStatus}
                        </span>
                      ) : (
                        <span style={{ color: '#cbd5e1', fontSize: '0.8rem' }}>-</span>
                      )}
                    </td>
                    <td style={{ padding: '14px 16px', color: '#475569', fontSize: '0.875rem' }}>
                      {new Date(log.fall_time).toLocaleString('ko-KR')}
                    </td>
                    <td style={{ padding: '14px 16px' }}>
                      <StatusButtons log={log} onUpdate={handleStatusUpdate} />
                    </td>
                    <td style={{ padding: '14px 16px' }}>
                      {(() => {
                        const clip = findClip(log.fall_time);
                        return clip ? (
                          <button
                            onClick={() => openVideo(clip, log)}
                            style={{ display: 'inline-flex', alignItems: 'center', gap: '4px', color: '#2563eb', fontWeight: '600', fontSize: '0.85rem', background: 'none', border: 'none', cursor: 'pointer', padding: 0 }}
                          >
                            <Video size={14} />재생
                          </button>
                        ) : (
                          <span style={{ color: '#cbd5e1', fontSize: '0.8rem' }}>-</span>
                        );
                      })()}
                    </td>
                  </tr>
                  );
                })}
              </tbody>
            </table>
          )}
        </div>

        {/* 페이지네이션 */}
        {totalPages > 1 && (
          <div style={{ display: 'flex', justifyContent: 'center', alignItems: 'center', gap: '8px', marginTop: '32px', flexWrap: 'wrap', paddingBottom: '32px' }}>
            <button
              onClick={() => setCurrentPage(p => Math.max(1, p - 1))}
              disabled={currentPage === 1}
              style={{
                padding: '8px 16px', borderRadius: '8px', border: '1px solid #e2e8f0', fontWeight: '600',
                backgroundColor: currentPage === 1 ? '#f8fafc' : '#fff',
                color: currentPage === 1 ? '#cbd5e1' : '#475569',
                cursor: currentPage === 1 ? 'not-allowed' : 'pointer',
              }}
            >이전</button>

            {pageNumbers.map((item, idx) =>
              item === '...'
                ? <span key={`e-${idx}`} style={{ color: '#94a3b8', padding: '0 4px' }}>…</span>
                : <button key={item} onClick={() => setCurrentPage(item)} style={{
                  padding: '8px 14px', borderRadius: '8px', fontWeight: '600', cursor: 'pointer',
                  border: currentPage === item ? 'none' : '1px solid #e2e8f0',
                  backgroundColor: currentPage === item ? '#3b82f6' : '#fff',
                  color: currentPage === item ? '#fff' : '#475569',
                }}>{item}</button>
            )}

            <button
              onClick={() => setCurrentPage(p => Math.min(totalPages, p + 1))}
              disabled={currentPage === totalPages}
              style={{
                padding: '8px 16px', borderRadius: '8px', border: '1px solid #e2e8f0', fontWeight: '600',
                backgroundColor: currentPage === totalPages ? '#f8fafc' : '#fff',
                color: currentPage === totalPages ? '#cbd5e1' : '#475569',
                cursor: currentPage === totalPages ? 'not-allowed' : 'pointer',
              }}
            >다음</button>
          </div>
        )}
      </main>
    </div>
    </>
  );
}
