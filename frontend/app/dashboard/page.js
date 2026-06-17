"use client";
import { useState, useEffect, useRef, useCallback } from 'react';
import { User, Stethoscope, Syringe, Calendar, X, AlertCircle, CheckCircle } from 'lucide-react';
import { useAuth } from '@/context/AuthContext';

const PIPELINE_BASE_URL = "http://10.50.119.22:5001";

const CCTV_CHANNELS = [
    { id: "CH1", label: "CH1_H.264 (1920x1080)", isActive: true,  streamUrl: `${PIPELINE_BASE_URL}/video_feed/1`, statusUrl: `${PIPELINE_BASE_URL}/api/status/1`, camId: "1" },
    { id: "CH2", label: "CH2_H.264 (1920x1080)", isActive: true,  streamUrl: `${PIPELINE_BASE_URL}/video_feed/2`, statusUrl: `${PIPELINE_BASE_URL}/api/status/2`, camId: "2" },
    { id: "CH3", label: "CH3_H.264 (1920x1080)", isActive: false, streamUrl: null, statusUrl: null, camId: "3" },
    { id: "CH4", label: "CH4_H.264 (1920x1080)", isActive: false, streamUrl: null, statusUrl: null, camId: "4" },
];

/* object-fit:contain 인 img 요소의 실제 렌더 영역 계산 */
function calcRegion(img) {
    if (!img || !img.naturalWidth || !img.naturalHeight) return null;
    const cW = img.clientWidth, cH = img.clientHeight;
    const nW = img.naturalWidth, nH = img.naturalHeight;
    if (!cW || !cH) return null;
    const cAR = cW / cH, nAR = nW / nH;
    let rW, rH, oX, oY;
    if (cAR > nAR) { rH = cH; rW = rH * nAR; oX = (cW - rW) / 2; oY = 0; }
    else            { rW = cW; rH = rW / nAR; oX = 0; oY = (cH - rH) / 2; }
    return { nW, nH, rW, rH, oX, oY };
}

function scaleBbox(bbox, reg) {
    if (!reg || !bbox) return null;
    const { nW, nH, rW, rH, oX, oY } = reg;
    const [x1, y1, x2, y2] = bbox;
    return { left: oX + (x1/nW)*rW, top: oY + (y1/nH)*rH, width: ((x2-x1)/nW)*rW, height: ((y2-y1)/nH)*rH };
}

/* 영상 위 클릭 가능 bbox 오버레이 — 해당 bbox 위에 마우스가 있을 때만 표시 (단, 낙상은 항상 표시) */
function PersonOverlay({ tracks, imgRef, onSelect }) {
    const [region, setRegion]   = useState(null);
    const [hoveredId, setHoveredId] = useState(null);

    useEffect(() => {
        const update = () => setRegion(calcRegion(imgRef.current));
        let lastNW = 0, lastNH = 0;
        const onLoad = () => {
            const img = imgRef.current;
            if (!img) return;
            const { naturalWidth: nW, naturalHeight: nH } = img;
            if (nW !== lastNW || nH !== lastNH) {
                lastNW = nW; lastNH = nH;
                setRegion(calcRegion(img));
            }
        };
        update();
        const ro = new ResizeObserver(update);
        const img = imgRef.current;
        if (img) {
            ro.observe(img);
            img.addEventListener('load', onLoad);
        }
        window.addEventListener('resize', update);
        return () => {
            ro.disconnect();
            window.removeEventListener('resize', update);
            if (img) img.removeEventListener('load', onLoad);
        };
    }, [imgRef]);

    return (
        <>
            {tracks.map(track => {
                const pos = scaleBbox(track.bbox, region);
                if (!pos || pos.width < 8) return null;
                const isFall    = track.fall_status === 'FALL!!';
                const hasId     = !!track.person_id;
                const isHovered = hoveredId === track.track_id;

                // 낙상인 경우 빨간색, ID가 있는 경우 초록색, 그 외 흰색
                const borderColor = isFall ? '#ef4444'
                                  : hasId  ? 'rgba(34,197,94,0.8)'
                                           : 'rgba(255,255,255,0.5)';

                // 낙상이면 항상 표시, 아니면 호버 시에만 표시
                const isVisible = isFall || isHovered;

                return (
                    <div
                        key={track.track_id}
                        onClick={e => { e.stopPropagation(); onSelect(track); }}
                        onMouseEnter={() => setHoveredId(track.track_id)}
                        onMouseLeave={() => setHoveredId(null)}
                        style={{
                            position: 'absolute',
                            left: pos.left, top: pos.top,
                            width: pos.width, height: pos.height,
                            border: isVisible ? `3px solid ${borderColor}` : '1px solid transparent',
                            borderRadius: 4,
                            background: isFall
                                ? 'rgba(239,68,68,0.15)'
                                : (isHovered ? 'rgba(255,255,255,0.06)' : 'transparent'),
                            boxShadow: isFall ? '0 0 15px rgba(239,68,68,0.6)' : 'none',
                            cursor: 'pointer',
                            zIndex: isFall ? 20 : 10,
                            pointerEvents: 'all',
                            transition: 'all 0.15s',
                            boxSizing: 'border-box',
                            animation: isFall ? 'pulse-border 1s infinite' : 'none',
                        }}
                        title={track.person_id || `Track #${track.track_id}`}
                    >
                        {isFall && (
                            <div style={{
                                position: 'absolute', top: -25, left: -3,
                                background: '#ef4444', color: '#fff',
                                padding: '2px 6px', fontSize: '10px', fontWeight: 800,
                                borderRadius: '4px 4px 4px 0', whiteSpace: 'nowrap'
                            }}>
                                ⚠️ FALL DETECTED
                            </div>
                        )}
                    </div>
                );
            })}
            <style jsx global>{`
                @keyframes pulse-border {
                    0% { border-color: #ef4444; box-shadow: 0 0 0px rgba(239,68,68,0.4); }
                    50% { border-color: #fca5a5; box-shadow: 0 0 20px rgba(239,68,68,0.8); }
                    100% { border-color: #ef4444; box-shadow: 0 0 0px rgba(239,68,68,0.4); }
                }
            `}</style>
        </>
    );
}

/* 사이드바 LIST 항목 아래에 표시되는 환자 정보 패널 */
function PatientPanel({ patient, track, onClose }) {
    const statusColor = patient?.status === '위험' ? '#ef4444'
                      : patient?.status === '관찰' ? '#f59e0b' : '#10b981';
    const statusBg    = patient?.status === '위험' ? '#fee2e2'
                      : patient?.status === '관찰' ? '#fef3c7' : '#dcfce7';

    return (
        <div className="patient-panel" style={{
            position: 'fixed', left: 0, width: 260,
            top: 366, bottom: 126,
            background: '#fff',
            borderTop: '2px solid #e2e8f0',
            borderRight: '1px solid #e2e8f0',
            zIndex: 1200,
            overflowY: 'auto',
            display: 'flex', flexDirection: 'column', gap: 10,
            padding: '12px 14px',
            boxShadow: '2px 0 10px rgba(0,0,0,0.06)',
        }}>
            {/* 헤더 */}
            <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
                <span style={{ fontSize: '0.72rem', fontWeight: 800, color: '#1e40af', letterSpacing: '0.8px', textTransform: 'uppercase' }}>
                    감지 환자
                </span>
                <button onClick={onClose} style={{ background: 'none', border: 'none', cursor: 'pointer', color: '#94a3b8', padding: 2, display: 'flex' }}>
                    <X size={15} />
                </button>
            </div>

            {/* 프로필 */}
            <div style={{ display: 'flex', gap: 10, alignItems: 'center' }}>
                <div style={{ width: 44, height: 44, borderRadius: 10, background: '#f1f5f9', display: 'flex', alignItems: 'center', justifyContent: 'center', overflow: 'hidden', flexShrink: 0, border: '1px solid #e2e8f0' }}>
                    {patient?.profile_image_url
                        ? <img src={patient.profile_image_url} alt={patient.name} style={{ width: '100%', height: '100%', objectFit: 'cover' }} />
                        : <User size={22} color="#94a3b8" />}
                </div>
                <div>
                    <div style={{ fontWeight: 700, fontSize: '0.97rem', color: '#1e293b' }}>
                        {patient?.name || '알 수 없음'}
                    </div>
                    <div style={{ fontSize: '0.75rem', color: '#64748b', marginTop: 1 }}>
                        {patient?.room ? `${patient.room}호` : `Track #${track.track_id}`}
                    </div>
                </div>
            </div>

            {patient ? (
                <>
                    {/* 상태 뱃지 */}
                    <div style={{ display: 'flex', alignItems: 'center', gap: 5, padding: '3px 10px', background: statusBg, borderRadius: 20, width: 'fit-content', fontSize: '0.75rem', fontWeight: 700, color: statusColor }}>
                        {patient.status === '위험' ? <AlertCircle size={11} /> : <CheckCircle size={11} />}
                        {patient.status}
                    </div>

                    {/* 상세 정보 */}
                    <div style={{ display: 'flex', flexDirection: 'column', gap: 7, fontSize: '0.78rem', color: '#475569' }}>
                        <div style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
                            <Stethoscope size={12} color="#94a3b8" />
                            담당의: <strong style={{ color: '#1e293b' }}>{patient.doctor}</strong>
                        </div>
                        <div style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
                            <Syringe size={12} color="#94a3b8" />
                            간호사: <strong style={{ color: '#1e293b' }}>{patient.nurse}</strong>
                        </div>
                        <div style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
                            <Calendar size={12} color="#94a3b8" />
                            {patient.admission_date}&nbsp;
                            <span style={{ color: '#3b82f6', fontWeight: 700 }}>({patient.d_day})</span>
                        </div>
                    </div>

                    {/* 태그 */}
                    {patient.tags?.length > 0 && (
                        <div style={{ display: 'flex', flexWrap: 'wrap', gap: 4 }}>
                            {patient.tags.map((tag, i) => (
                                <span key={i} style={{ padding: '2px 7px', background: '#f1f5f9', color: '#475569', borderRadius: 4, fontSize: '0.7rem', fontWeight: 500 }}>
                                    {tag}
                                </span>
                            ))}
                        </div>
                    )}
                </>
            ) : (
                <div style={{ fontSize: '0.78rem', color: '#94a3b8', textAlign: 'center', lineHeight: 1.6, marginTop: 4 }}>
                    알 수 없는 사용자입니다<br />
                    <span style={{ fontSize: '0.7rem' }}>Track #{track.track_id}</span>
                </div>
            )}


            {/* 낙상 상태 */}
            {track.fall_status && track.fall_status !== 'WAIT' && (
                <div style={{
                    padding: '6px 10px', borderRadius: 6, marginTop: 'auto',
                    background: track.fall_status === 'FALL!!' ? '#fee2e2' : '#dcfce7',
                    color:      track.fall_status === 'FALL!!' ? '#ef4444' : '#10b981',
                    fontSize: '0.76rem', fontWeight: 700, display: 'flex', alignItems: 'center', gap: 5,
                }}>
                    {track.fall_status === 'FALL!!' ? <AlertCircle size={12} /> : <CheckCircle size={12} />}
                    {track.fall_status === 'FALL!!' ? '낙상 감지!' : '정상 활동'}
                    {track.fall_score > 0 && <span style={{ marginLeft: 'auto', fontWeight: 400, opacity: 0.7 }}>{(track.fall_score * 100).toFixed(0)}%</span>}
                </div>
            )}
        </div>
    );
}


/* ── 메인 대시보드 ── */
export default function Dashboard() {
    const { user, loading: authLoading } = useAuth();

    if (!authLoading && !user) {
        return null;
    }

    const [selectedCam, setSelectedCam]     = useState(null);
    const [camStatus, setCamStatus]         = useState({});
    // 채널별 트랙: { "1": [...], "2": [...] }
    const [tracksByCam, setTracksByCam]     = useState({});
    // 채널별 위치 레이블: { "1": "병실 1", "2": "복도" }
    const [locationByCam, setLocationByCam] = useState({});
    const [selectedTrack, setSelectedTrack] = useState(null);
    const [isVisible, setIsVisible]         = useState(true);
    const gridImgRef   = useRef(null);
    const singleImgRef = useRef(null);

    /* Page Visibility API — 탭 숨김 시 스트림·폴링 일시정지 */
    useEffect(() => {
        const handleVisibility = () => setIsVisible(!document.hidden);
        document.addEventListener('visibilitychange', handleVisibility);
        return () => document.removeEventListener('visibilitychange', handleVisibility);
    }, []);

    /* 채널별 파이프라인 상태 폴링 (500ms) */
    useEffect(() => {
        const activeChs = CCTV_CHANNELS.filter(c => c.isActive && c.statusUrl);
        const timers = {};
        const ctrls  = {};

        const poll = async (ch) => {
            if (document.hidden) {
                timers[ch.id] = setTimeout(() => poll(ch), 5000);
                return;
            }
            ctrls[ch.id] = new AbortController();
            try {
                const res  = await fetch(ch.statusUrl, { signal: ctrls[ch.id].signal });
                const json = await res.json();
                setTracksByCam(prev => ({ ...prev, [ch.camId]: json.tracks || [] }));
                if (json.location) setLocationByCam(prev => ({ ...prev, [ch.camId]: json.location }));
            } catch (e) {
                if (e.name === 'AbortError') return;
            }
            timers[ch.id] = setTimeout(() => poll(ch), 500);
        };

        const onVisibility = () => {
            if (!document.hidden) {
                activeChs.forEach(ch => {
                    clearTimeout(timers[ch.id]);
                    ctrls[ch.id]?.abort();
                    poll(ch);
                });
            }
        };

        document.addEventListener('visibilitychange', onVisibility);
        activeChs.forEach(ch => poll(ch));
        return () => {
            activeChs.forEach(ch => {
                clearTimeout(timers[ch.id]);
                ctrls[ch.id]?.abort();
            });
            document.removeEventListener('visibilitychange', onVisibility);
        };
    }, []);

    const handleSelect = useCallback((track) => {
        setSelectedTrack({ track, patient: track.patient_info ?? null });
    }, []);

    const allTracks  = Object.values(tracksByCam).flat();
    const isAnyFall  = allTracks.some(t => t.fall_status === 'FALL!!');

    return (
        <div className={`dashboard-app ${isAnyFall ? 'fall-detected-mode' : ''}`}>
            {/* 낙상 발생 시 전체 화면 빨간색 경고 오버레이 (약하게) */}
            {isAnyFall && (
                <div className="fall-alert-overlay" />
            )}

            {/* 낙상 경고 배너 */}
            {isAnyFall && (
                <div className="fall-alert-banner">
                    <AlertCircle size={24} />
                    <div className="fall-alert-text">
                        <strong>긴급 상황:</strong> 낙상이 감지되었습니다! 즉시 확인이 필요합니다.
                    </div>
                </div>
            )}

            {/* 환자 정보 패널 */}
            {selectedTrack && (
                <PatientPanel
                    patient={selectedTrack.patient}
                    track={selectedTrack.track}
                    onClose={() => setSelectedTrack(null)}
                />
            )}

            <section className="map-container">
                {/* Action Bar */}
                <div className="action-bar">
                    <div className="action-bar-left">
                        <h2>Real-time Monitoring</h2>
                        <span className={`status-badge ${isAnyFall ? 'status-badge-fall' : ''}`}>
                            <span className={`status-dot ${isAnyFall ? 'status-dot-fall' : ''}`} />{isAnyFall ? 'EMERGENCY' : 'LIVE'}
                        </span>
                    </div>
                </div>

                {/* Camera Views */}
                <div className="floor-wrapper">
                    {/* ── 4채널 GRID VIEW - CSS hide로 img 연결 유지 ── */}
                    <div
                        className="cctv-grid-container"
                        style={{ display: selectedCam ? 'none' : undefined }}
                    >
                        <div className="cctv-grid">
                            {CCTV_CHANNELS.map((ch, idx) => {
                                const chTracks       = tracksByCam[ch.camId] || [];
                                const isFallOnThisCam = ch.isActive && chTracks.some(t => t.fall_status === 'FALL!!');
                                return (
                                    <div key={ch.id}
                                        className={`cam-feed ${ch.isActive ? (idx % 2 === 0 ? 'cam-feed-dark' : 'cam-feed-light') : 'cam-feed-empty'} ${isFallOnThisCam ? 'cam-feed-fall' : ''}`}
                                        onClick={() => { if (ch.isActive) setSelectedCam(ch.id); }}
                                        style={{ cursor: ch.isActive ? 'pointer' : 'default' }}>
                                        <span className="cam-feed-ch-label">{locationByCam[ch.camId] || ch.label}</span>
                                        {ch.isActive && (
                                            <>
                                                {camStatus[ch.id] && (
                                                    <div className="cam-feed-rec">
                                                        <span className="rec-dot" />REC
                                                    </div>
                                                )}
                                                {!selectedCam && isVisible && (
                                                    <img
                                                        ref={idx === 0 ? gridImgRef : null}
                                                        src={ch.streamUrl}
                                                        alt={`${ch.id} Stream`}
                                                        className="cam-feed-img"
                                                        style={{ pointerEvents: 'none' }}
                                                        onLoad={() => setCamStatus(prev => ({ ...prev, [ch.id]: true }))}
                                                        onError={() => setCamStatus(prev => ({ ...prev, [ch.id]: false }))}
                                                    />
                                                )}
                                                {idx === 0 && !selectedCam && (
                                                    <PersonOverlay
                                                        tracks={chTracks}
                                                        imgRef={gridImgRef}
                                                        onSelect={handleSelect}
                                                    />
                                                )}
                                            </>
                                        )}
                                    </div>
                                );
                            })}
                        </div>
                    </div>

                    {/* ── SINGLE CAM VIEW ── */}
                    {(() => {
                        const selCh    = CCTV_CHANNELS.find(c => c.id === selectedCam);
                        const selTracks = tracksByCam[selCh?.camId] || [];
                        const isFall   = selTracks.some(t => t.fall_status === 'FALL!!');
                        return (
                    <div
                        className={`single-video-container ${isFall ? 'cam-feed-fall' : ''}`}
                        style={{ display: selectedCam ? undefined : 'none' }}
                    >
                        {selectedCam && isVisible && (
                            <img
                                ref={singleImgRef}
                                id="camera-stream"
                                src={selCh?.streamUrl ?? ''}
                                alt={`${selectedCam} Stream`}
                                className="cam-feed-img"
                            />
                        )}
                        {selectedCam && (
                            <PersonOverlay
                                tracks={selTracks}
                                imgRef={singleImgRef}
                                onSelect={handleSelect}
                            />
                        )}
                        <div className="video-caption">
                            {locationByCam[CCTV_CHANNELS.find(c => c.id === selectedCam)?.camId] || CCTV_CHANNELS.find(c => c.id === selectedCam)?.label || selectedCam} 확대 보기
                        </div>
                        <button onClick={() => setSelectedCam(null)} className="btn-back-map" style={{ left: 'auto', right: '16px', transform: 'none' }}>
                            돌아가기 ✕
                        </button>
                    </div>
                        );
                    })()}
                </div>
            </section>

            <style jsx global>{`
                .fall-alert-banner {
                    position: fixed;
                    top: 24px;
                    left: 50%;
                    transform: translateX(-50%);
                    background: #ef4444;
                    color: white;
                    padding: 12px 24px;
                    border-radius: 12px;
                    display: flex;
                    align-items: center;
                    gap: 12px;
                    z-index: 2000;
                    box-shadow: 0 10px 25px rgba(239, 68, 68, 0.5);
                    animation: slideDown 0.3s ease-out, pulse-banner 2s infinite;
                }
                .fall-alert-text {
                    font-size: 1rem;
                    font-weight: 500;
                }
                .fall-alert-overlay {
                    position: fixed;
                    inset: 0;
                    background: rgba(239, 68, 68, 0.1);
                    border: 8px solid #ef4444;
                    pointer-events: none;
                    z-index: 1500;
                    animation: flash-overlay 1s infinite;
                }
                .cam-feed-fall {
                    border: 4px solid #ef4444 !important;
                    box-shadow: inset 0 0 30px rgba(239, 68, 68, 0.5);
                    animation: flash-border 1s infinite;
                }
                @keyframes slideDown {
                    from { transform: translateX(-50%) translateY(-100%); opacity: 0; }
                    to { transform: translateX(-50%) translateY(0); opacity: 1; }
                }
                @keyframes pulse-banner {
                    0% { transform: translateX(-50%) scale(1); }
                    50% { transform: translateX(-50%) scale(1.05); }
                    100% { transform: translateX(-50%) scale(1); }
                }
                @keyframes flash-overlay {
                    0% { opacity: 0.3; }
                    50% { opacity: 0.6; }
                    100% { opacity: 0.3; }
                }
                @keyframes flash-border {
                    0% { border-color: #ef4444; }
                    50% { border-color: #fca5a5; }
                    100% { border-color: #ef4444; }
                }
                .status-badge-fall {
                    background: rgba(239, 68, 68, 0.1) !important;
                    color: #ef4444 !important;
                    border: 1px solid #ef4444;
                }
                .status-dot-fall {
                    background: #ef4444 !important;
                    animation: dot-pulse 0.5s ease-in-out infinite !important;
                }
            `}</style>
        </div>
    );
}
