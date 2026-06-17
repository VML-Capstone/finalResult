"use client";
import { useState, useEffect } from 'react';
import Link from 'next/link';
import { useRouter, usePathname } from 'next/navigation';
import { supabase } from '../utils/supabase';
import { useAuth } from '@/context/AuthContext';
import { Home, LayoutDashboard, FileText, Users, LogOut, User as UserIcon, Menu, X, ShieldCheck } from 'lucide-react';

export default function Sidebar() {
    const { user, role, loading } = useAuth();
    const router = useRouter();
    const pathname = usePathname();
    const [mobileOpen, setMobileOpen] = useState(false);

    /* 사이드바 열릴 때 body 스크롤 잠금 (배경 스크롤 방지) */
    useEffect(() => {
        if (mobileOpen) {
            document.body.classList.add('sidebar-is-open');
        } else {
            document.body.classList.remove('sidebar-is-open');
        }
        return () => document.body.classList.remove('sidebar-is-open');
    }, [mobileOpen]);

    /* 페이지 이동 시 사이드바 닫기 */
    useEffect(() => {
        setMobileOpen(false);
    }, [pathname]);

    if (pathname === '/') return null;

    const handleLogout = async () => {
        await supabase.auth.signOut();
        router.push('/');
    };

    const closeMobile = () => setMobileOpen(false);

    const username = user?.email?.split('@')[0] || '';

    return (
        <>
            {/* 모바일 햄버거 버튼 */}
            <button
                className="sidebar-toggle-btn"
                onClick={() => setMobileOpen(v => !v)}
                aria-label="메뉴 열기/닫기"
            >
                {mobileOpen ? <X size={20} /> : <Menu size={20} />}
            </button>

            {/* 모바일 배경 오버레이 */}
            <div
                className={`sidebar-backdrop${mobileOpen ? ' sidebar-open' : ''}`}
                onClick={closeMobile}
            />

            <aside className={`global-sidebar${mobileOpen ? ' sidebar-open' : ''}`}>
                {/* Top: Logo */}
                <div className="sidebar-logo-container">
                    <Link href="/home" style={{ textDecoration: 'none' }} onClick={closeMobile}>
                        <div className="sidebar-logo">
                            <img src="/logo.png" alt="늘봄 Logo" className="logo-image" />
                            <span className="logo-text">늘봄</span>
                        </div>
                    </Link>
                </div>

                {/* Middle: Navigation */}
                <nav className="sidebar-nav">
                    <Link href="/home" className={`sidebar-link ${pathname === '/home' ? 'active' : ''}`} onClick={closeMobile}>
                        <Home size={20} />
                        <span>HOME</span>
                    </Link>
                    <Link href="/dashboard" className={`sidebar-link ${pathname === '/dashboard' ? 'active' : ''}`} onClick={closeMobile}>
                        <LayoutDashboard size={20} />
                        <span>DASHBOARD</span>
                    </Link>
                    <Link href="/logs" className={`sidebar-link ${pathname.startsWith('/logs') ? 'active' : ''}`} onClick={closeMobile}>
                        <FileText size={20} />
                        <span>LOGS</span>
                    </Link>
                    <Link href="/list" className={`sidebar-link ${pathname.startsWith('/list') ? 'active' : ''}`} onClick={closeMobile}>
                        <Users size={20} />
                        <span>LIST</span>
                    </Link>
{role === 'admin' && (
                        <Link href="/manage" className={`sidebar-link ${pathname === '/manage' ? 'active' : ''}`} onClick={closeMobile}>
                            <ShieldCheck size={20} />
                            <span>MANAGE</span>
                        </Link>
                    )}
                </nav>

                {/* Bottom: User Profile & Logout */}
                <div className="sidebar-footer">
                    {user ? (
                        <div className="user-profile-card">
                            <div className="user-info">
                                <div className="user-avatar">
                                    <UserIcon size={18} color="#475569" />
                                </div>
                                <div className="user-details">
                                    <span className="user-name">{username} 님</span>
                                    <span className="user-role">{role === 'admin' ? '관리자' : '일반 열람자'}</span>
                                </div>
                            </div>
                            <button onClick={handleLogout} className="logout-btn" title="로그아웃">
                                <LogOut size={18} />
                                <span>로그아웃</span>
                            </button>
                        </div>
                    ) : (
                        <div className="loading-user"></div>
                    )}
                </div>
            </aside>
        </>
    );
}
