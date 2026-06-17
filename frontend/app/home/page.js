"use client";
import React, { useState, useEffect, useCallback } from 'react';
import { useRouter } from 'next/navigation';
import { supabase } from '@/utils/supabase';
import { Users, AlertTriangle, Video, Activity, Bell, ShieldCheck, ArrowRight } from 'lucide-react';
import { useAuth } from '@/context/AuthContext';
import { BarChart, Bar, XAxis, YAxis, CartesianGrid, Tooltip, ResponsiveContainer } from 'recharts';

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
    rows.forEach(r => { counts[new Date(r.fall_time).getHours()]++; });
    return counts.map((count, h) => ({ hour: `${h}시`, count }));
}

export default function Home() {
    const router = useRouter();
    const { user, role, loading: authLoading } = useAuth();
    const [stats, setStats] = useState({
        totalPatients: 0,
        highRiskPatients: 0,
        activeCameras: 0,
        todayFalls: 0
    });
    const [recentAlerts, setRecentAlerts] = useState([]);
    const [loading, setLoading] = useState(true);
    const [highRiskList, setHighRiskList] = useState([]);
    const [todayFallsList, setTodayFallsList] = useState([]);
    const [panelMode, setPanelMode] = useState(null); // null | 'highRisk' | 'todayFalls'
    const [graphData, setGraphData] = useState({ byDay: [], byHour: [] });
    const [alertPage, setAlertPage] = useState(1);

    const ALERT_PAGE_SIZE = 5;
    const GRID_PAGE_SIZE  = 4;

    // Secondary security check: if not loading but no user, don't render anything
    // This handles cases where AuthGuard might have a race condition during hydration
    if (!authLoading && !user) {
        return null;
    }

    const fetchDashboardData = useCallback(async () => {
        try {
            const [patientRes, fallsRes, recentRes, activeCamCount] = await Promise.all([
                supabase.from('patients').select('*'),
                supabase.from('danger_detections').select('*, patients(name)').gte('fall_time', (() => { const d = new Date(); d.setHours(0,0,0,0); return d.toISOString(); })()).order('fall_time', { ascending: false }),
                supabase.from('danger_detections').select('*, patients(name)').order('fall_time', { ascending: false }).limit(30),
                fetch("http://10.50.119.22:5001/api/cameras", { signal: AbortSignal.timeout(3000) }).then(r => r.ok ? r.json() : { active: 0 }).then(d => d.active ?? 0).catch(() => 0),
            ]);

            if (patientRes.error) console.error("patients error:", patientRes.error);
            if (fallsRes.error) console.error("falls error:", fallsRes.error);

            const activePatients = (patientRes.data || []).filter(p => p.status !== '삭제됨');
            const highRiskFiltered = activePatients.filter(p => p.status === '위험' || p.status === '관찰');

            setHighRiskList(highRiskFiltered);
            setTodayFallsList(fallsRes.data || []);
            if (!recentRes.error) setRecentAlerts(recentRes.data || []);

            setStats({
                totalPatients: activePatients.length,
                highRiskPatients: highRiskFiltered.length,
                activeCameras: activeCamCount,
                todayFalls: (fallsRes.data || []).length,
            });
        } catch (err) {
            console.error("fetchDashboardData error:", err);
        } finally {
            setLoading(false);
        }
    }, []);

    useEffect(() => {
        const sevenDaysAgo = new Date();
        sevenDaysAgo.setDate(sevenDaysAgo.getDate() - 6);
        sevenDaysAgo.setHours(0, 0, 0, 0);
        supabase
            .from('danger_detections')
            .select('fall_time')
            .gte('fall_time', sevenDaysAgo.toISOString())
            .then(({ data, error }) => {
                if (!error) {
                    const rows = data || [];
                    setGraphData({ byDay: buildDayData(rows), byHour: buildHourData(rows) });
                }
            });
    }, []);

    useEffect(() => { setAlertPage(1); }, [panelMode]);

    useEffect(() => {
        fetchDashboardData();

        // 환자·낙상 테이블 변경 시 실시간 업데이트
        const patientsChannel = supabase
            .channel('patients-realtime')
            .on('postgres_changes', { event: '*', schema: 'public', table: 'patients' }, fetchDashboardData)
            .subscribe();

        const detectionsChannel = supabase
            .channel('detections-realtime')
            .on('postgres_changes', { event: '*', schema: 'public', table: 'danger_detections' }, fetchDashboardData)
            .subscribe();

        // 카메라 상태는 30초마다 폴링 (HTTP 엔드포인트라 구독 불가)
        const cameraInterval = setInterval(fetchDashboardData, 30000);

        return () => {
            supabase.removeChannel(patientsChannel);
            supabase.removeChannel(detectionsChannel);
            clearInterval(cameraInterval);
        };
    }, [fetchDashboardData]);

    return (
        <div className="home-page-root" style={{ height: '100vh', overflowY: 'auto', backgroundColor: '#f5f7fa', display: 'flex', flexDirection: 'column', alignItems: 'center' }}>
            <div style={{ maxWidth: '1200px', width: '100%', paddingBottom: '40px' }}>
                {/* Header Section */}
                <div style={{ marginBottom: '30px' }}>
                    <h1 style={{ fontSize: '2.2rem', fontWeight: '800', color: '#1e293b', display: 'flex', alignItems: 'center', gap: '12px', margin: 0 }}>
                        <ShieldCheck size={36} color="#3b82f6" />
                        늘봄 시스템
                    </h1>
                    <p style={{ color: '#64748b', fontSize: '1.05rem', marginTop: '10px' }}>
                        현재 병원 내 환자 현황 및 실시간 안전 모니터링 상태를 확인합니다.
                    </p>
                </div>

                {/* KPI Cards */}
                <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(min(240px, 100%), 1fr))', gap: '20px', marginBottom: '40px' }}>
                    <StatCard title="총 등록 환자" value={loading ? '-' : stats.totalPatients} icon={<Users size={26} color="#3b82f6" />} />
                    <StatCard title="집중 관찰 요망" value={loading ? '-' : stats.highRiskPatients} icon={<AlertTriangle size={26} color="#f59e0b" />} highlight={stats.highRiskPatients > 0} active={panelMode === 'highRisk'} onClick={() => setPanelMode(v => v === 'highRisk' ? null : 'highRisk')} />
                    <StatCard title="가동 중인 카메라" value={loading ? '-' : `${stats.activeCameras}대`} icon={<Video size={26} color="#10b981" />} />
                    <StatCard title="금일 낙상 감지" value={loading ? '-' : `${stats.todayFalls}건`} icon={<Activity size={26} color="#ef4444" />} highlight={stats.todayFalls > 0} active={panelMode === 'todayFalls'} onClick={() => setPanelMode(v => v === 'todayFalls' ? null : 'todayFalls')} />
                </div>

                {/* Main Content Grid */}
                <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(min(400px, 100%), 1fr))', gap: '24px' }}>
                    {/* Alert / Detail Panel */}
                    {(() => {
                        const listData = panelMode === 'highRisk' ? highRiskList
                            : panelMode === 'todayFalls' ? todayFallsList
                            : recentAlerts;
                        const pageSize = panelMode === 'highRisk' ? GRID_PAGE_SIZE : ALERT_PAGE_SIZE;
                        const totalPages = Math.max(1, Math.ceil(listData.length / pageSize));
                        const safePage = Math.min(alertPage, totalPages);
                        const pageSlice = listData.slice((safePage - 1) * pageSize, safePage * pageSize);

                        return (
                        <div style={{ backgroundColor: '#fff', borderRadius: '16px', padding: '24px', boxShadow: '0 4px 6px -1px rgba(0, 0, 0, 0.05)', display: 'flex', flexDirection: 'column', height: '420px' }}>
                            {/* Header */}
                            <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: '16px', flexShrink: 0 }}>
                                <h2 style={{ fontSize: '1.1rem', fontWeight: '700', color: '#1e293b', display: 'flex', alignItems: 'center', gap: '8px', margin: 0 }}>
                                    {panelMode === 'highRisk' ? (
                                        <><AlertTriangle size={18} color="#f59e0b" />집중 관찰 대상 환자</>
                                    ) : panelMode === 'todayFalls' ? (
                                        <><Activity size={18} color="#ef4444" />금일 낙상 감지 목록</>
                                    ) : (
                                        <><Bell size={18} color="#ef4444" />최근 낙상 감지 알림</>
                                    )}
                                </h2>
                                {panelMode ? (
                                    <button onClick={() => setPanelMode(null)} style={{ fontSize: '0.85rem', color: '#64748b', background: 'none', border: 'none', cursor: 'pointer', fontWeight: '600' }}>
                                        ✕ 닫기
                                    </button>
                                ) : (
                                    <button onClick={() => router.push('/logs')} style={{ fontSize: '0.85rem', color: '#3b82f6', background: 'none', border: 'none', cursor: 'pointer', fontWeight: '600', display: 'flex', alignItems: 'center', gap: '4px' }}>
                                        전체 보기 <ArrowRight size={14} />
                                    </button>
                                )}
                            </div>

                            {/* Content */}
                            <div className="scroll-area" style={{ flex: 1, minHeight: 0, overflowY: 'auto', paddingRight: '4px' }}>
                            {loading ? (
                                <div style={{ padding: '40px', textAlign: 'center', color: '#94a3b8' }}>데이터를 불러오는 중입니다...</div>
                            ) : listData.length === 0 ? (
                                <div style={{ padding: '40px 20px', textAlign: 'center', color: '#94a3b8', backgroundColor: '#f8fafc', borderRadius: '12px', height: '100%', display: 'flex', alignItems: 'center', justifyContent: 'center' }}>
                                    {panelMode === 'highRisk' ? '집중 관찰 대상 환자가 없습니다.' : panelMode === 'todayFalls' ? '오늘 감지된 낙상 이벤트가 없습니다.' : '최근 발생한 낙상 알림이 없습니다.'}
                                </div>
                            ) : panelMode === 'highRisk' ? (
                                <div style={{ display: 'grid', gridTemplateColumns: 'repeat(2, 1fr)', gap: '10px' }}>
                                    {pageSlice.map((p, idx) => (
                                        <div key={p.id || idx} style={{
                                            padding: '12px', borderRadius: '12px',
                                            border: p.status === '위험' ? '1px solid #fca5a5' : '1px solid #fcd34d',
                                            backgroundColor: p.status === '위험' ? '#fff7f7' : '#fffbeb',
                                            display: 'flex', flexDirection: 'column', gap: '5px'
                                        }}>
                                            <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
                                                <span style={{ fontWeight: '700', fontSize: '0.9rem', color: '#1e293b' }}>{p.name || '이름 없음'}</span>
                                                <span style={{
                                                    fontSize: '0.68rem', fontWeight: '700', padding: '2px 7px', borderRadius: '20px',
                                                    backgroundColor: p.status === '위험' ? '#fee2e2' : '#fef3c7',
                                                    color: p.status === '위험' ? '#ef4444' : '#d97706'
                                                }}>{p.status}</span>
                                            </div>
                                            <span style={{ fontSize: '0.78rem', color: '#64748b' }}>병실: {p.room || '-'}</span>
                                            {(p.age || p.gender) && <span style={{ fontSize: '0.78rem', color: '#64748b' }}>{`${p.age ? p.age + '세' : ''} ${p.gender || ''}`.trim()}</span>}
                                        </div>
                                    ))}
                                </div>
                            ) : (
                                <div style={{ display: 'flex', flexDirection: 'column', gap: '5px' }}>
                                    {pageSlice.map((item, idx) => (
                                        <div key={item.id || idx} style={{
                                            padding: '8px 12px', borderRadius: '10px', border: '1px solid #f1f5f9',
                                            display: 'flex', justifyContent: 'space-between', alignItems: 'center',
                                            backgroundColor: '#fff', transition: 'background-color 0.15s'
                                        }}
                                        onMouseEnter={e => e.currentTarget.style.backgroundColor = '#f8fafc'}
                                        onMouseLeave={e => e.currentTarget.style.backgroundColor = '#fff'}>
                                            <div style={{ display: 'flex', flexDirection: 'column', gap: '3px' }}>
                                                <span style={{ fontWeight: '700', color: '#0f172a', fontSize: '0.88rem' }}>
                                                    CAM_{String(item.camera_no).padStart(2, '0')}
                                                </span>
                                                <span style={{ fontSize: '0.78rem', color: '#64748b' }}>
                                                    환자: {item.patients?.name || '미식별'}
                                                </span>
                                            </div>
                                            <div style={{ display: 'flex', flexDirection: 'column', alignItems: 'flex-end', gap: '3px' }}>
                                                <span style={{ fontSize: '0.73rem', color: '#94a3b8', fontWeight: '500' }}>
                                                    {new Date(item.fall_time).toLocaleString('ko-KR', { 
                                                        month: '2-digit', 
                                                        day: '2-digit', 
                                                        hour: '2-digit', 
                                                        minute: '2-digit' 
                                                    })}
                                                </span>
                                            </div>
                                        </div>
                                    ))}
                                </div>
                            )}
                            </div>

                            {/* Pagination */}
                            {totalPages > 1 && (
                                <div style={{ display: 'flex', justifyContent: 'center', alignItems: 'center', gap: '6px', marginTop: '12px', flexShrink: 0 }}>
                                    <button
                                        onClick={() => setAlertPage(p => Math.max(1, p - 1))}
                                        disabled={safePage === 1}
                                        style={{ padding: '5px 12px', borderRadius: '6px', border: '1px solid #e2e8f0', fontWeight: '600', fontSize: '0.8rem', cursor: safePage === 1 ? 'not-allowed' : 'pointer', backgroundColor: safePage === 1 ? '#f8fafc' : '#fff', color: safePage === 1 ? '#cbd5e1' : '#475569' }}
                                    >이전</button>
                                    {Array.from({ length: totalPages }, (_, i) => i + 1).map(n => (
                                        <button key={n} onClick={() => setAlertPage(n)} style={{ padding: '5px 10px', borderRadius: '6px', fontWeight: '600', fontSize: '0.8rem', cursor: 'pointer', border: safePage === n ? 'none' : '1px solid #e2e8f0', backgroundColor: safePage === n ? '#3b82f6' : '#fff', color: safePage === n ? '#fff' : '#475569' }}>
                                            {n}
                                        </button>
                                    ))}
                                    <button
                                        onClick={() => setAlertPage(p => Math.min(totalPages, p + 1))}
                                        disabled={safePage === totalPages}
                                        style={{ padding: '5px 12px', borderRadius: '6px', border: '1px solid #e2e8f0', fontWeight: '600', fontSize: '0.8rem', cursor: safePage === totalPages ? 'not-allowed' : 'pointer', backgroundColor: safePage === totalPages ? '#f8fafc' : '#fff', color: safePage === totalPages ? '#cbd5e1' : '#475569' }}
                                    >다음</button>
                                </div>
                            )}
                        </div>
                        );
                    })()}

                    {/* Fall Charts */}
                    <div style={{ display: 'flex', flexDirection: 'column', gap: '16px', height: '420px' }}>
                        <div style={{ background: '#fff', borderRadius: '16px', border: '1px solid #e2e8f0', padding: '20px', flex: 1 }}>
                            <h2 style={{ margin: '0 0 12px', fontSize: '0.95rem', fontWeight: '700', color: '#475569' }}>
                                최근 7일 낙상 건수
                            </h2>
                            <ResponsiveContainer width="100%" height="85%">
                                <BarChart data={graphData.byDay} margin={{ top: 4, right: 8, left: -20, bottom: 0 }}>
                                    <CartesianGrid strokeDasharray="3 3" stroke="#f1f5f9" />
                                    <XAxis dataKey="date" tick={{ fontSize: 12, fill: '#94a3b8' }} />
                                    <YAxis allowDecimals={false} tick={{ fontSize: 12, fill: '#94a3b8' }} />
                                    <Tooltip
                                        contentStyle={{ borderRadius: '8px', border: '1px solid #e2e8f0', fontSize: '0.85rem' }}
                                        formatter={(v) => [v, '낙상 건수']}
                                    />
                                    <Bar dataKey="count" fill="#3b82f6" radius={[4, 4, 0, 0]} />
                                </BarChart>
                            </ResponsiveContainer>
                        </div>
                        <div style={{ background: '#fff', borderRadius: '16px', border: '1px solid #e2e8f0', padding: '20px', flex: 1 }}>
                            <h2 style={{ margin: '0 0 12px', fontSize: '0.95rem', fontWeight: '700', color: '#475569' }}>
                                시간대별 낙상 분포 (최근 7일)
                            </h2>
                            <ResponsiveContainer width="100%" height="85%">
                                <BarChart data={graphData.byHour} margin={{ top: 4, right: 8, left: -20, bottom: 0 }}>
                                    <CartesianGrid strokeDasharray="3 3" stroke="#f1f5f9" />
                                    <XAxis dataKey="hour" interval={3} tick={{ fontSize: 11, fill: '#94a3b8' }} />
                                    <YAxis allowDecimals={false} tick={{ fontSize: 12, fill: '#94a3b8' }} />
                                    <Tooltip
                                        contentStyle={{ borderRadius: '8px', border: '1px solid #e2e8f0', fontSize: '0.85rem' }}
                                        formatter={(v) => [v, '낙상 건수']}
                                    />
                                    <Bar dataKey="count" fill="#f59e0b" radius={[4, 4, 0, 0]} />
                                </BarChart>
                            </ResponsiveContainer>
                        </div>
                    </div>
                </div>
            </div>
            
            {/* 런타임 다크모드 리셋을 위한 스타일 추가 */}
            <style dangerouslySetInnerHTML={{__html: `
                body { background-color: #f5f7fa !important; }
            `}} />
        </div>
    );
}

const StatCard = ({ title, value, icon, highlight, active, onClick }) => (
    <div
        onClick={onClick}
        style={{
            backgroundColor: '#fff', padding: '23px', borderRadius: '16px',
            border: `2px solid ${active ? '#3b82f6' : highlight ? '#ef4444' : '#e2e8f0'}`,
            boxShadow: active ? '0 4px 12px rgba(59,130,246,0.2)' : highlight ? '0 4px 12px rgba(239,68,68,0.15)' : '0 4px 6px -1px rgba(0,0,0,0.05)',
            display: 'flex', alignItems: 'center', gap: '20px',
            transition: 'transform 0.2s ease, border-color 0.15s ease, box-shadow 0.15s ease',
            cursor: onClick ? 'pointer' : 'default', userSelect: 'none'
        }}
        onMouseEnter={e => e.currentTarget.style.transform = 'translateY(-3px)'}
        onMouseLeave={e => e.currentTarget.style.transform = 'translateY(0)'}
    >
        <div style={{ padding: '14px', backgroundColor: active ? '#eff6ff' : highlight ? '#fee2e2' : '#f8fafc', borderRadius: '14px', flexShrink: 0 }}>
            {icon}
        </div>
        <div style={{ flex: 1, minWidth: 0 }}>
            <p style={{ color: '#64748b', fontSize: '0.9rem', fontWeight: '600', margin: 0, marginBottom: '6px' }}>{title}</p>
            <h3 style={{ color: '#0f172a', fontSize: '1.8rem', fontWeight: '800', margin: 0 }}>{value}</h3>
        </div>
        {onClick && <span style={{ fontSize: '1.1rem', color: active ? '#3b82f6' : '#94a3b8', transition: 'transform 0.2s', transform: active ? 'rotate(180deg)' : 'rotate(0deg)', flexShrink: 0 }}>▾</span>}
    </div>
);

