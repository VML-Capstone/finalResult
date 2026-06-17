"use client";
import React, { useState, useEffect, useMemo } from 'react';
import { supabase } from '@/utils/supabase';
import { User, Shield, ShieldCheck, Mail, Phone, Plus, Trash2, Search, X, Lock, Key, Building2 } from 'lucide-react';
import { useAuth } from '@/context/AuthContext';
import { useRouter } from 'next/navigation';

export default function ManageUsers() {
    const { user: currentUser, role, loading: authLoading } = useAuth();

    if (!authLoading && !currentUser) {
        return null;
    }

    const router = useRouter();
    const [users, setUsers] = useState([]);
    const [loading, setLoading] = useState(true);

    // 검색/필터
    const [searchQuery, setSearchQuery] = useState('');

    // Modal State
    const [isModalOpen, setIsModalOpen] = useState(false);
    const [isSubmitting, setIsSubmitting] = useState(false);

    // Form State
    const [formData, setFormData] = useState({
        email: '',
        password: '',
        name: '',
        phone: '',
        role: 'viewer',
        userType: 'nurse',
        department: '',
    });

    const DEPARTMENTS = ['외과', '응급의학과', '내과'];

    useEffect(() => {
        if (!authLoading && role !== 'admin') {
            router.push('/home');
        }
    }, [role, authLoading, router]);

    const fetchUsers = async () => {
        setLoading(true);
        try {
            const { data: { session } } = await supabase.auth.getSession();
            if (!session) return;

            const res = await fetch('/api/admin/users', {
                headers: {
                    'Authorization': `Bearer ${session.access_token}`
                }
            });
            if (res.ok) {
                const data = await res.json();
                setUsers(data);
            } else {
                console.error('Failed to fetch users');
            }
        } catch (err) {
            console.error('Error fetching users:', err);
        } finally {
            setLoading(false);
        }
    };

    useEffect(() => {
        if (role === 'admin') {
            fetchUsers();
        }
    }, [role]);

    const filteredUsers = useMemo(() => {
        return users.filter(u => {
            const name = u.name || '';
            const email = u.email || '';
            const dept = u.department || '';
            return name.toLowerCase().includes(searchQuery.toLowerCase()) || 
                   email.toLowerCase().includes(searchQuery.toLowerCase()) ||
                   dept.toLowerCase().includes(searchQuery.toLowerCase());
        });
    }, [users, searchQuery]);

    const handleOpenModal = () => {
        setFormData({
            email: '',
            password: '',
            name: '',
            phone: '',
            role: 'viewer',
            userType: 'nurse',
            department: '',
        });
        setIsModalOpen(true);
    };

    const handleCloseModal = () => {
        setIsModalOpen(false);
    };

    const handleChange = (e) => {
        const { name, value } = e.target;
        setFormData(prev => ({ ...prev, [name]: value }));
    };

    const handleSubmit = async (e) => {
        e.preventDefault();
        if (isSubmitting) return;
        setIsSubmitting(true);

        try {
            const { data: { session } } = await supabase.auth.getSession();
            const res = await fetch('/api/admin/users', {
                method: 'POST',
                headers: {
                    'Content-Type': 'application/json',
                    'Authorization': `Bearer ${session.access_token}`
                },
                body: JSON.stringify(formData),
            });

            if (res.ok) {
                alert('사용자가 성공적으로 추가되었습니다.');
                handleCloseModal();
                fetchUsers();
            } else {
                const errData = await res.json();
                alert(`사용자 추가 실패: ${errData.error || '알 수 없는 오류'}`);
            }
        } catch (err) {
            console.error('Error adding user:', err);
            alert('사용자 추가 중 오류가 발생했습니다.');
        } finally {
            setIsSubmitting(false);
        }
    };

    const handleDelete = async (userId, userName) => {
        if (!window.confirm(`"${userName || userId}" 사용자를 정말 삭제하시겠습니까?\n이 작업은 되돌릴 수 없습니다.`)) {
            return;
        }

        try {
            const { data: { session } } = await supabase.auth.getSession();
            const res = await fetch(`/api/admin/users?id=${userId}`, {
                method: 'DELETE',
                headers: {
                    'Authorization': `Bearer ${session.access_token}`
                }
            });

            if (res.ok) {
                alert('사용자가 삭제되었습니다.');
                fetchUsers();
            } else {
                const errData = await res.json();
                alert(`사용자 삭제 실패: ${errData.error || '알 수 없는 오류'}`);
            }
        } catch (err) {
            console.error('Error deleting user:', err);
            alert('사용자 삭제 중 오류가 발생했습니다.');
        }
    };

    const handleResetPassword = async (userId, userName) => {
        if (!window.confirm(`"${userName || userId}" 사용자의 비밀번호를 "1234"로 초기화하시겠습니까?`)) {
            return;
        }

        try {
            const { data: { session } } = await supabase.auth.getSession();
            const res = await fetch('/api/admin/users', {
                method: 'PATCH',
                headers: {
                    'Content-Type': 'application/json',
                    'Authorization': `Bearer ${session.access_token}`
                },
                body: JSON.stringify({ userId, newPassword: '1234' }),
            });

            if (res.ok) {
                alert('비밀번호가 "1234"로 성공적으로 초기화되었습니다.');
            } else {
                const errData = await res.json();
                alert(`비밀번호 초기화 실패: ${errData.error || '알 수 없는 오류'}`);
            }
        } catch (err) {
            console.error('Error resetting password:', err);
            alert('비밀번호 초기화 중 오류가 발생했습니다.');
        }
    };

    if (authLoading || (loading && users.length === 0)) {
        return <div style={{ height: '100vh', display: 'flex', alignItems: 'center', justifyContent: 'center' }}>데이터 로딩 중...</div>;
    }

    if (role !== 'admin') return null;

    return (
        <div className="page-root" style={{ display: 'flex', flexDirection: 'column', backgroundColor: '#f5f7fa', minHeight: '100vh' }}>
            <main className="page-content-area">
                <div className="manage-page-header" style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: '30px' }}>
                    <h1 style={{ color: '#2c3e50', fontSize: '2rem', fontWeight: 'bold' }}>
                        계정 관리 (MANAGE ACCOUNTS)
                    </h1>

                    <button
                        onClick={handleOpenModal}
                        style={{
                            display: 'flex', alignItems: 'center', gap: '8px',
                            padding: '12px 24px', backgroundColor: '#3b82f6', color: 'white',
                            border: 'none', borderRadius: '12px', fontSize: '1rem', fontWeight: '600',
                            cursor: 'pointer', boxShadow: '0 4px 6px rgba(59, 130, 246, 0.2)',
                            transition: 'all 0.2s ease',
                        }}
                        onMouseEnter={(e) => (e.currentTarget.style.backgroundColor = '#2563eb')}
                        onMouseLeave={(e) => (e.currentTarget.style.backgroundColor = '#3b82f6')}
                    >
                        <Plus size={20} />
                        계정 추가
                    </button>
                </div>

                {/* 검색 바 */}
                <div style={{ position: 'relative', marginBottom: '32px', maxWidth: '500px' }}>
                    <Search size={18} style={{ position: 'absolute', left: '16px', top: '50%', transform: 'translateY(-50%)', color: '#94a3b8' }} />
                    <input
                        value={searchQuery}
                        onChange={(e) => setSearchQuery(e.target.value)}
                        placeholder="이름, 이메일, 부서 검색..."
                        style={{
                            width: '100%', padding: '14px 16px 14px 48px',
                            border: '1px solid #e2e8f0', borderRadius: '12px',
                            fontSize: '1rem', outline: 'none', backgroundColor: '#fff',
                            color: '#1e293b', boxShadow: '0 2px 4px rgba(0,0,0,0.02)'
                        }}
                    />
                </div>

                {/* 사용자 테이블 */}
                <div style={{ backgroundColor: '#fff', borderRadius: '16px', overflow: 'hidden', boxShadow: '0 4px 20px rgba(0,0,0,0.05)' }}>
                    <div style={{ overflowX: 'auto', WebkitOverflowScrolling: 'touch' }}>
                    <table className="user-table" style={{ width: '100%', borderCollapse: 'collapse', textAlign: 'left', minWidth: '600px' }}>
                        <thead>
                            <tr style={{ backgroundColor: '#f8fafc', borderBottom: '1px solid #e2e8f0' }}>
                                <th style={thStyle}>사용자 / 부서</th>
                                <th style={thStyle}>이메일</th>
                                <th style={thStyle}>연락처</th>
                                <th style={thStyle}>권한</th>
                                <th style={{ ...thStyle, textAlign: 'right' }}>관리</th>
                            </tr>
                        </thead>
                        <tbody>
                            {filteredUsers.length > 0 ? filteredUsers.map((u) => (
                                <tr key={u.id} style={{ borderBottom: '1px solid #f1f5f9', transition: 'background-color 0.1s' }} onMouseEnter={(e) => e.currentTarget.style.backgroundColor = '#fbfcfd'} onMouseLeave={(e) => e.currentTarget.style.backgroundColor = 'transparent'}>
                                    <td style={tdStyle}>
                                        <div style={{ display: 'flex', alignItems: 'center', gap: '12px' }}>
                                            <div style={{ width: '36px', height: '36px', borderRadius: '10px', backgroundColor: '#e2e8f0', display: 'flex', alignItems: 'center', justifyContent: 'center', color: '#64748b' }}>
                                                <User size={20} />
                                            </div>
                                            <div style={{ display: 'flex', flexDirection: 'column', gap: '2px' }}>
                                                <div style={{ display: 'flex', alignItems: 'center', gap: '6px' }}>
                                                    <span style={{ fontWeight: '600', color: '#1e293b' }}>{u.name || '이름 없음'}</span>
                                                    <span style={{
                                                        padding: '2px 6px', borderRadius: '4px', fontSize: '0.7rem', fontWeight: 'bold',
                                                        backgroundColor: u.userType === 'doctor' ? '#e0e7ff' : '#fce7f3',
                                                        color: u.userType === 'doctor' ? '#4f46e5' : '#db2777'
                                                    }}>
                                                        {u.userType === 'doctor' ? '의사' : '간호사'}
                                                    </span>
                                                </div>
                                                <span style={{ fontSize: '0.75rem', color: '#94a3b8' }}>{u.department || '부서 미지정'}</span>
                                            </div>
                                        </div>
                                    </td>
                                    <td style={tdStyle}>
                                        <div style={{ display: 'flex', alignItems: 'center', gap: '8px', color: '#64748b' }}>
                                            <Mail size={14} />
                                            {u.email || '—'}
                                        </div>
                                    </td>
                                    <td style={tdStyle}>
                                        <div style={{ display: 'flex', alignItems: 'center', gap: '8px', color: '#64748b' }}>
                                            <Phone size={14} />
                                            {u.phone || '—'}
                                        </div>
                                    </td>
                                    <td style={tdStyle}>
                                        <div style={{
                                            display: 'inline-flex', alignItems: 'center', gap: '6px',
                                            padding: '4px 12px', borderRadius: '20px', fontSize: '0.85rem', fontWeight: 'bold',
                                            backgroundColor: u.role === 'admin' ? '#f0f9ff' : '#f8fafc',
                                            color: u.role === 'admin' ? '#0369a1' : '#64748b',
                                            border: `1px solid ${u.role === 'admin' ? '#bae6fd' : '#e2e8f0'}`
                                        }}>
                                            {u.role === 'admin' ? <ShieldCheck size={14} /> : <Shield size={14} />}
                                            {u.role === 'admin' ? '관리자' : '일반'}
                                        </div>
                                    </td>
                                    <td style={{ ...tdStyle, textAlign: 'right' }}>
                                        <div style={{ display: 'flex', justifyContent: 'flex-end', gap: '8px' }}>
                                            <button
                                                onClick={() => handleResetPassword(u.id, u.name)}
                                                style={{
                                                    padding: '8px', borderRadius: '8px', border: '1px solid #e2e8f0',
                                                    backgroundColor: 'transparent', color: '#64748b', cursor: 'pointer',
                                                    transition: 'all 0.2s'
                                                }}
                                                onMouseEnter={(e) => { e.currentTarget.style.backgroundColor = '#f1f5f9'; e.currentTarget.style.color = '#1e293b'; }}
                                                onMouseLeave={(e) => { e.currentTarget.style.backgroundColor = 'transparent'; e.currentTarget.style.color = '#64748b'; }}
                                                title="비밀번호 초기화 (1234)"
                                            >
                                                <Key size={18} />
                                            </button>
                                            {u.id !== currentUser?.id ? (
                                                <button
                                                    onClick={() => handleDelete(u.id, u.name)}
                                                    style={{
                                                        padding: '8px', borderRadius: '8px', border: '1px solid #fee2e2',
                                                        backgroundColor: 'transparent', color: '#ef4444', cursor: 'pointer',
                                                        transition: 'all 0.2s'
                                                    }}
                                                    onMouseEnter={(e) => { e.currentTarget.style.backgroundColor = '#fee2e2' }}
                                                    onMouseLeave={(e) => { e.currentTarget.style.backgroundColor = 'transparent' }}
                                                    title="계정 삭제"
                                                >
                                                    <Trash2 size={18} />
                                                </button>
                                            ) : (
                                                <span style={{ fontSize: '0.85rem', color: '#94a3b8', fontStyle: 'italic', padding: '8px' }}>본인</span>
                                            )}
                                        </div>
                                    </td>
                                </tr>
                            )) : (
                                <tr>
                                    <td colSpan="5" style={{ textAlign: 'center', padding: '60px', color: '#94a3b8' }}>
                                        {searchQuery ? '검색 결과가 없습니다.' : '등록된 사용자가 없습니다.'}
                                    </td>
                                </tr>
                            )}
                        </tbody>
                    </table>
                    </div>
                </div>
            </main>

            {/* Modal */}
            {isModalOpen && (
                <div style={{
                    position: 'fixed', top: 0, left: 0, right: 0, bottom: 0,
                    backgroundColor: 'rgba(0, 0, 0, 0.4)',
                    display: 'flex', alignItems: 'center', justifyContent: 'center',
                    zIndex: 1000, backdropFilter: 'blur(4px)', padding: '16px'
                }}>
                    <div style={{
                        backgroundColor: '#fff', padding: '32px', borderRadius: '20px',
                        width: '100%', maxWidth: '480px', boxShadow: '0 20px 25px -5px rgba(0, 0, 0, 0.1)',
                        position: 'relative', maxHeight: '90vh', overflowY: 'auto'
                    }}>
                        <button onClick={handleCloseModal} style={{ position: 'absolute', top: '20px', right: '20px', border: 'none', background: 'none', cursor: 'pointer', color: '#94a3b8' }}>
                            <X size={24} />
                        </button>

                        <h2 style={{ margin: '0 0 8px 0', color: '#1e293b', fontSize: '1.5rem', fontWeight: '700' }}>새 계정 추가</h2>
                        <p style={{ margin: '0 0 24px 0', color: '#64748b', fontSize: '0.9rem' }}>새로운 관리자 또는 일반 열람자 계정을 생성합니다.</p>

                        <form onSubmit={handleSubmit} style={{ display: 'flex', flexDirection: 'column', gap: '20px' }}>
                            <div>
                                <label style={formLabelStyle}>이메일 (로그인 ID)</label>
                                <div style={{ position: 'relative' }}>
                                    <Mail size={18} style={{ position: 'absolute', left: '12px', top: '50%', transform: 'translateY(-50%)', color: '#94a3b8' }} />
                                    <input required type="email" name="email" value={formData.email} onChange={handleChange} placeholder="example@email.com" style={formInputStyle} />
                                </div>
                            </div>

                            <div>
                                <label style={formLabelStyle}>비밀번호</label>
                                <div style={{ position: 'relative' }}>
                                    <Lock size={18} style={{ position: 'absolute', left: '12px', top: '50%', transform: 'translateY(-50%)', color: '#94a3b8' }} />
                                    <input required type="password" name="password" value={formData.password} onChange={handleChange} placeholder="••••••••" style={formInputStyle} />
                                </div>
                            </div>

                            <div className="manage-form-row" style={{ display: 'flex', gap: '12px' }}>
                                <div style={{ flex: 1 }}>
                                    <label style={formLabelStyle}>직업 유형</label>
                                    <select name="userType" value={formData.userType} onChange={handleChange} style={{ ...formInputStyle, paddingLeft: '12px', appearance: 'none', backgroundImage: 'url("data:image/svg+xml,%3Csvg xmlns=\'http://www.w3.org/2000/svg\' fill=\'none\' viewBox=\'0 0 24 24\' stroke=\'%2394a3b8\'%3E%3Cpath stroke-linecap=\'round\' stroke-linejoin=\'round\' stroke-width=\'2\' d=\'M19 9l-7 7-7-7\'%3E%3C/path%3E%3C/svg%3E")', backgroundRepeat: 'no-repeat', backgroundPosition: 'right 12px center', backgroundSize: '16px' }}>
                                        <option value="nurse">간호사</option>
                                        <option value="doctor">의사</option>
                                    </select>
                                </div>
                                <div style={{ flex: 1 }}>
                                    <label style={formLabelStyle}>권한</label>
                                    <select name="role" value={formData.role} onChange={handleChange} style={{ ...formInputStyle, paddingLeft: '12px', appearance: 'none', backgroundImage: 'url("data:image/svg+xml,%3Csvg xmlns=\'http://www.w3.org/2000/svg\' fill=\'none\' viewBox=\'0 0 24 24\' stroke=\'%2394a3b8\'%3E%3Cpath stroke-linecap=\'round\' stroke-linejoin=\'round\' stroke-width=\'2\' d=\'M19 9l-7 7-7-7\'%3E%3C/path%3E%3C/svg%3E")', backgroundRepeat: 'no-repeat', backgroundPosition: 'right 12px center', backgroundSize: '16px' }}>
                                        <option value="viewer">일반 열람자</option>
                                        <option value="admin">관리자</option>
                                    </select>
                                </div>
                            </div>

                            <div className="manage-form-row" style={{ display: 'flex', gap: '12px' }}>
                                <div style={{ flex: 1 }}>
                                    <label style={formLabelStyle}>부서</label>
                                    <div style={{ position: 'relative' }}>
                                        <Building2 size={18} style={{ position: 'absolute', left: '12px', top: '50%', transform: 'translateY(-50%)', color: '#94a3b8' }} />
                                        <select name="department" value={formData.department} onChange={handleChange} style={{ ...formInputStyle, appearance: 'none', backgroundImage: 'url("data:image/svg+xml,%3Csvg xmlns=\'http://www.w3.org/2000/svg\' fill=\'none\' viewBox=\'0 0 24 24\' stroke=\'%2394a3b8\'%3E%3Cpath stroke-linecap=\'round\' stroke-linejoin=\'round\' stroke-width=\'2\' d=\'M19 9l-7 7-7-7\'%3E%3C/path%3E%3C/svg%3E")', backgroundRepeat: 'no-repeat', backgroundPosition: 'right 12px center', backgroundSize: '16px' }}>
                                            <option value="">부서 선택</option>
                                            {DEPARTMENTS.map(dept => (
                                                <option key={dept} value={dept}>{dept}</option>
                                            ))}
                                        </select>
                                    </div>
                                </div>
                                <div style={{ flex: 1 }}>
                                    <label style={formLabelStyle}>연락처</label>
                                    <div style={{ position: 'relative' }}>
                                        <Phone size={18} style={{ position: 'absolute', left: '12px', top: '50%', transform: 'translateY(-50%)', color: '#94a3b8' }} />
                                        <input name="phone" value={formData.phone} onChange={handleChange} placeholder="010-0000-0000" style={{ ...formInputStyle, paddingLeft: '40px' }} />
                                    </div>
                                </div>
                            </div>

                            <div style={{ display: 'flex', gap: '12px', marginTop: '12px' }}>
                                <button type="button" onClick={handleCloseModal} disabled={isSubmitting} style={{
                                    flex: 1, padding: '12px', border: '1px solid #e2e8f0', backgroundColor: '#fff',
                                    borderRadius: '12px', cursor: 'pointer', fontWeight: '600', color: '#64748b'
                                }}>취소</button>
                                <button type="submit" disabled={isSubmitting} style={{
                                    flex: 2, padding: '12px', border: 'none',
                                    backgroundColor: isSubmitting ? '#93c5fd' : '#3b82f6',
                                    color: '#fff', borderRadius: '12px', cursor: isSubmitting ? 'not-allowed' : 'pointer', fontWeight: '600'
                                }}>
                                    {isSubmitting ? '처리 중...' : '계정 생성'}
                                </button>
                            </div>
                        </form>
                    </div>
                </div>
            )}

            <style dangerouslySetInnerHTML={{__html: `
                body { background-color: #f5f7fa !important; }
                @media (max-width: 768px) {
                    .manage-page-header { flex-direction: column !important; align-items: flex-start !important; gap: 12px !important; margin-bottom: 20px !important; }
                    .manage-page-header h1 { font-size: 1.4rem !important; }
                    .manage-form-row { flex-direction: column !important; }
                    .user-table th, .user-table td { padding: 12px 14px !important; }
                }
                @media (max-width: 480px) {
                    .manage-page-header h1 { font-size: 1.2rem !important; }
                    .user-table th:nth-child(3), .user-table td:nth-child(3) { display: none !important; }
                }
            `}} />
        </div>
    );
}

const thStyle = {
    padding: '16px 24px',
    fontSize: '0.85rem',
    color: '#64748b',
    fontWeight: '600',
    textTransform: 'uppercase',
    letterSpacing: '0.025em'
};

const tdStyle = {
    padding: '20px 24px',
    fontSize: '0.95rem',
    color: '#1e293b'
};

const formLabelStyle = {
    display: 'block',
    marginBottom: '8px',
    fontSize: '0.9rem',
    color: '#475569',
    fontWeight: '600'
};

const formInputStyle = {
    width: '100%',
    padding: '12px 12px 12px 40px',
    border: '1px solid #e2e8f0',
    borderRadius: '10px',
    fontSize: '0.95rem',
    outline: 'none',
    boxSizing: 'border-box',
    transition: 'border-color 0.2s',
    color: '#1e293b'
};
