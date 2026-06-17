"use client";
import React, { useState, useRef, useEffect, useMemo } from 'react';
import { supabase } from '@/utils/supabase';
import { User, Stethoscope, Syringe, Calendar, Edit2, AlertCircle, CheckCircle, Plus, Camera as CameraIcon, ScanFace, Search } from 'lucide-react';
import { useAuth } from '@/context/AuthContext';
import { useRouter } from 'next/navigation';

export default function PatientList() {
  const { user, role, loading: authLoading } = useAuth();

  if (!authLoading && !user) {
    return null;
  }

  const router = useRouter();
  const [patients, setPatients] = useState([]);
  const [nursesList, setNursesList] = useState([]);
  const [doctorsList, setDoctorsList] = useState([]);

  // 검색/필터
  const [searchQuery, setSearchQuery] = useState('');
  const [statusFilter, setStatusFilter] = useState('전체');

  // 페이지네이션
  const PAGE_SIZE = 9;
  const [currentPage, setCurrentPage] = useState(1);

  const filteredPatients = useMemo(() => {
    return patients.filter(p => {
      const matchSearch = p.name.includes(searchQuery) || (p.room && p.room.includes(searchQuery));
      const matchStatus = statusFilter === '전체' || p.status === statusFilter;
      return matchSearch && matchStatus;
    });
  }, [patients, searchQuery, statusFilter]);

  const totalPages = Math.max(1, Math.ceil(filteredPatients.length / PAGE_SIZE));

  const paginatedPatients = useMemo(() => {
    const start = (currentPage - 1) * PAGE_SIZE;
    return filteredPatients.slice(start, start + PAGE_SIZE);
  }, [filteredPatients, currentPage]);

  const handleSearchChange = (e) => {
    setSearchQuery(e.target.value);
    setCurrentPage(1);
  };

  const handleStatusFilter = (status) => {
    setStatusFilter(status);
    setCurrentPage(1);
  };

  useEffect(() => {
    const fetchPatients = async () => {
      try {
        const { data, error } = await supabase
          .from('patients')
          .select('*, doctors(id, name)')
          .order('created_at', { ascending: false });

        if (error) throw error;

        if (data) {
          const formattedPatients = data
            .filter(p => p.status !== '삭제됨')
            .map(p => ({
              id: p.id,
              room: p.room || "미지정",
              name: p.name,
              status: p.status || "안정",
              doctor_id: p.doctor_id || "",
              doctor: p.doctors?.name || "담당의사",
              nurse: p.nurse || "담당간호사",
              admissionDate: p.admission_date ? p.admission_date : (p.created_at ? p.created_at.split('T')[0] : "알수없음"),
              dDay: p.d_day || "D+?",
              tags: p.tags && p.tags.length > 0 ? p.tags : [`#${p.age || '연령미상'}`, `#${p.gender === '남' || p.gender === 'M' ? '남성' : (p.gender ? '여성' : '성별미상')}`],
              imageUrl: p.profile_image_url || "",
              face_db_name: p.face_db_name || "",
            }));
          setPatients(formattedPatients);
        }
      } catch (err) {
        console.error('Error fetching patients:', err);
      }
    };

    const fetchNurses = async () => {
      try {
        const { data, error } = await supabase
          .from('nurses')
          .select('name')
          .order('name', { ascending: true });
        
        if (error) throw error;
        if (data) {
          setNursesList(data.map(n => n.name));
        }
      } catch (err) {
        console.error('Error fetching nurses:', err);
      }
    };

    const fetchDoctors = async () => {
      try {
        const { data, error } = await supabase
          .from('doctors')
          .select('id, name')
          .order('name', { ascending: true });
        
        if (error) throw error;
        if (data) {
          setDoctorsList(data);
        }
      } catch (err) {
        console.error('Error fetching doctors:', err);
      }
    };

    fetchPatients();
    fetchNurses();
    fetchDoctors();

    // 낙상 감지로 인한 환자 상태 변경 실시간 반영
    const channel = supabase
      .channel('patients-status-watch')
      .on('postgres_changes', { event: 'UPDATE', schema: 'public', table: 'patients' }, (payload) => {
        const updated = payload.new;
        setPatients(prev => prev.map(p =>
          p.id === updated.id ? { ...p, status: updated.status } : p
        ));
      })
      .subscribe();

    return () => { supabase.removeChannel(channel); };
  }, [role, authLoading]);

  // Modal State
  const [isModalOpen, setIsModalOpen] = useState(false);
  const [modalMode, setModalMode] = useState('add');
  const [isSubmitting, setIsSubmitting] = useState(false);

  // Form State
  const [formData, setFormData] = useState({
    id: null,
    room: '',
    name: '',
    status: '안정',
    doctor_id: '',
    nurse: '',
    admissionDate: '',
    dDay: '',
    tags: '',
    imageUrl: '',
    face_db_name: '',
  });

  // Photo State
  const fileInputRef = useRef(null);
  const facePhotosInputRef = useRef(null);
  const [profileImageFile, setProfileImageFile] = useState(null);
  const [facePhotos, setFacePhotos] = useState([]);
  const [faceEnrollResult, setFaceEnrollResult] = useState(null); // null | 'ok' | 'error'

  const resetPhotoState = () => {
    setProfileImageFile(null);
    setFacePhotos([]);
    setFaceEnrollResult(null);
  };

  const handleOpenModal = (mode, patient = null) => {
    setModalMode(mode);
    resetPhotoState();
    if (mode === 'edit' && patient) {
      setFormData({
        ...patient,
        tags: patient.tags ? patient.tags.join(', ') : '',
        face_db_name: patient.face_db_name || patient.name,
      });
    } else {
      setFormData({
        id: null,
        room: '',
        name: '',
        status: '안정',
        doctor_id: '',
        nurse: '',
        admissionDate: new Date().toISOString().split('T')[0],
        dDay: 'D+0',
        tags: '',
        imageUrl: '',
        face_db_name: '',
      });
    }
    setIsModalOpen(true);
  };

  const handleCloseModal = () => {
    resetPhotoState();
    setIsModalOpen(false);
  };

  const handleChange = (e) => {
    const { name, value } = e.target;
    setFormData(prev => ({ ...prev, [name]: value }));
  };

  const handleImageUpload = (e) => {
    const file = e.target.files[0];
    if (file) {
      setProfileImageFile(file);
      const reader = new FileReader();
      reader.onloadend = () => {
        setFormData(prev => ({ ...prev, imageUrl: reader.result }));
      };
      reader.readAsDataURL(file);
    }
  };

  const handleImageClick = () => {
    if (fileInputRef.current) fileInputRef.current.click();
  };

  const handleFacePhotosChange = (e) => {
    const files = Array.from(e.target.files).filter(f => f.type.startsWith('image/'));
    setFacePhotos(prev => {
      const existing = new Set(prev.map(f => f.name + f.size));
      return [...prev, ...files.filter(f => !existing.has(f.name + f.size))];
    });
    e.target.value = '';
  };

  const handleFacePhotoRemove = (idx) => {
    setFacePhotos(prev => prev.filter((_, i) => i !== idx));
  };

  const handleDelete = async () => {
    if (window.confirm("환자정보를 삭제하시겠습니까?\n(리스트에서 사라지지만 데이터베이스엔 남습니다.)")) {
      try {
        const { error } = await supabase.from('patients').update({ status: '삭제됨' }).eq('id', formData.id);
        if (error) throw error;
        setPatients(patients.filter(p => p.id !== formData.id));
        handleCloseModal();
      } catch (err) {
        console.error("Error deleting patient:", err);
        alert("환자 정보 삭제 중 오류가 발생했습니다.");
      }
    }
  };

  const handleSubmit = async (e) => {
    e.preventDefault();
    if (isSubmitting) return;
    setIsSubmitting(true);

    const processedTags = formData.tags
      ? formData.tags.split(',').map(tag => tag.trim()).filter(tag => tag !== '').map(tag => tag.startsWith('#') ? tag : `#${tag}`)
      : [];

    // 임시 resident_no 생성 (기존 데이터 유지 로직이 없으므로 새로 생성)
    const randomId = Math.floor(Math.random() * 1000000).toString().padStart(6, '0');
    const randomId2 = Math.floor(Math.random() * 10000000).toString().padStart(7, '0');

    const payload = {
      room: formData.room,
      name: formData.name,
      resident_no: formData.resident_no || `${randomId}-${randomId2}`,
      status: formData.status,
      doctor_id: formData.doctor_id || null,
      nurse: formData.nurse,
      admission_date: formData.admissionDate,
      d_day: formData.dDay,
      tags: processedTags,
    };

    try {
      let patientId = formData.id;
      let basePatient = null;

      // 1. 기본 환자 정보 저장 (또는 수정)
      if (modalMode === 'add') {
        const { data, error } = await supabase.from('patients').insert([payload]).select('*, doctors(id, name)');
        if (error) {
          console.error('환자 추가 실패:', error);
          alert(`환자 추가 실패: ${error.message}`);
          setIsSubmitting(false);
          return;
        }
        basePatient = data[0];
        patientId = basePatient.id;
      } else {
        const originalPatient = patients.find(p => p.id === formData.id);
        const originalStatus = originalPatient?.status;
        if (
          formData.status === '안정' &&
          (originalStatus === '위험' || originalStatus === '관찰')
        ) {
          const confirmed = window.confirm(
            `현재 환자 상태가 '${originalStatus}'입니다.\n'안정'으로 복구하시겠습니까?\n낙상 이벤트가 모두 처리되었는지 확인해 주세요.`
          );
          if (!confirmed) {
            setIsSubmitting(false);
            return;
          }
        }
        const { data, error } = await supabase.from('patients').update(payload).eq('id', formData.id).select('*, doctors(id, name)');
        if (error) {
          console.error('환자 정보 수정 실패:', error);
          alert(`환자 정보 수정 실패: ${error.message}`);
          setIsSubmitting(false);
          return;
        }
        basePatient = data[0];
      }

      // 2. 프로필 사진 업로드 (새 파일이 선택된 경우만)
      let finalProfileUrl = (formData.imageUrl && !formData.imageUrl.startsWith('data:'))
        ? formData.imageUrl : (basePatient.profile_image_url || "");

      if (profileImageFile && patientId) {
        try {
          const fd = new FormData();
          fd.append('file', profileImageFile);
          fd.append('patientId', patientId);
          const res = await fetch('/api/upload-profile', { method: 'POST', body: fd });
          if (res.ok) {
            const { url } = await res.json();
            finalProfileUrl = url;
            // Supabase에 URL 저장
            const { error: updateErr } = await supabase.from('patients').update({ profile_image_url: url }).eq('id', patientId);
            if (updateErr) {
              console.error('프로필 URL 저장 실패:', updateErr);
              alert(`사진은 서버에 저장되었으나 DB 업데이트에 실패했습니다: ${updateErr.message}\n(patients 테이블에 profile_image_url 컬럼이 있는지 확인해주세요)`);
            }
          } else {
            const errData = await res.json();
            alert(`사진 업로드 실패: ${errData.error || '서버 오류'}`);
          }
        } catch (uploadErr) {
          console.error('프로필 사진 업로드 중 오류:', uploadErr);
          alert("사진 업로드 서버 연결 실패");
        }
      }

      // 3. 얼굴 인식 DB 등록 (3장 이상 선택 시)
      let finalFaceDbName = formData.face_db_name || (basePatient.face_db_name || "");
      if (facePhotos.length >= 3 && patientId) {
        const enrollName = formData.name;
        const fd = new FormData();
        fd.append('name', enrollName);
        facePhotos.forEach(f => fd.append('files', f));
        try {
          const res = await fetch('/api/enroll-face', { method: 'POST', body: fd });
          const data = await res.json();
          if (res.ok) {
            setFaceEnrollResult('ok');
            finalFaceDbName = enrollName;
            const { error: updateErr } = await supabase.from('patients').update({ face_db_name: enrollName }).eq('id', patientId);
            if (updateErr) {
              console.error('face_db_name 저장 실패:', updateErr);
              alert(`얼굴 인식은 등록되었으나 DB 업데이트에 실패했습니다: ${updateErr.message}\n(patients 테이블에 face_db_name 컬럼이 있는지 확인해주세요)`);
            }
          } else {
            setFaceEnrollResult('error');
            alert(`얼굴 등록 실패: ${data.detail || '서버 오류'}`);
          }
        } catch (enrollErr) {
          console.error('얼굴 등록 오류:', enrollErr);
          setFaceEnrollResult('error');
          alert(`얼굴 등록 서버 연결 실패`);
        }
      }

      // 4. 로컬 상태 업데이트
      const finalPatient = {
        id: patientId,
        room: basePatient.room || "미지정",
        name: basePatient.name,
        status: basePatient.status || "안정",
        doctor_id: basePatient.doctor_id || "",
        doctor: basePatient.doctors?.name || "담당의사",
        nurse: basePatient.nurse || "담당간호사",
        admissionDate: basePatient.admission_date || (basePatient.created_at ? basePatient.created_at.split('T')[0] : "알수없음"),
        dDay: basePatient.d_day || "D+?",
        tags: (basePatient.tags && basePatient.tags.length > 0) ? basePatient.tags : [],
        imageUrl: finalProfileUrl || "",
        face_db_name: finalFaceDbName || "",
      };

      if (modalMode === 'add') {
        setPatients([finalPatient, ...patients]);
      } else {
        setPatients(patients.map(pat => pat.id === patientId ? finalPatient : pat));
      }

      handleCloseModal();
    } catch (err) {
      console.error("Error saving patient:", err);
      alert("환자 정보 저장 중 오류가 발생했습니다.");
    } finally {
      setIsSubmitting(false);
    }
  };

  if (authLoading) return <div style={{ height: '100vh', display: 'flex', alignItems: 'center', justifyContent: 'center' }}>권한 확인 중...</div>;

  return (
    <div className="page-root" style={{ display: 'flex', flexDirection: 'column', backgroundColor: '#f5f7fa' }}>
      <main className="page-content-area">
        <div className="list-page-header" style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: '30px' }}>
          <h1 style={{ color: '#2c3e50', fontSize: '2rem', fontWeight: 'bold' }}>
            환자 목록 (PATIENT LIST)
          </h1>

          {role === 'admin' && (
            <button
              onClick={() => handleOpenModal('add')}
              style={{
                display: 'flex', alignItems: 'center', gap: '8px',
                padding: '10px 20px', backgroundColor: '#10b981', color: 'white',
                border: 'none', borderRadius: '8px', fontSize: '1rem', fontWeight: '600',
                cursor: 'pointer', boxShadow: '0 4px 6px rgba(16, 185, 129, 0.2)',
                transition: 'background-color 0.2s ease, transform 0.1s ease',
              }}
              onMouseEnter={(e) => (e.currentTarget.style.backgroundColor = '#059669')}
              onMouseLeave={(e) => (e.currentTarget.style.backgroundColor = '#10b981')}
              onMouseDown={(e) => (e.currentTarget.style.transform = 'scale(0.98)')}
              onMouseUp={(e) => (e.currentTarget.style.transform = 'scale(1)')}
            >
              <Plus size={20} />
              환자 추가
            </button>
          )}
        </div>

        {/* 검색 + 상태 필터 바 */}
        <div style={{ display: 'flex', gap: '12px', marginBottom: '24px', flexWrap: 'wrap', alignItems: 'center' }}>
          <div style={{ position: 'relative', flex: '1', minWidth: '200px' }}>
            <Search size={16} style={{ position: 'absolute', left: '12px', top: '50%', transform: 'translateY(-50%)', color: '#94a3b8', pointerEvents: 'none' }} />
            <input
              value={searchQuery}
              onChange={handleSearchChange}
              placeholder="이름 또는 호수 검색..."
              style={{
                width: '100%', padding: '10px 12px 10px 36px',
                border: '1px solid #e2e8f0', borderRadius: '8px',
                fontSize: '0.9rem', outline: 'none', backgroundColor: '#fff',
                color: '#1e293b',
              }}
            />
          </div>
          <div style={{ display: 'flex', gap: '8px', flexWrap: 'wrap' }}>
            {['전체', '안정', '관찰', '위험'].map(s => (
              <button key={s} onClick={() => handleStatusFilter(s)} style={{
                padding: '8px 16px', borderRadius: '20px', fontWeight: '600',
                fontSize: '0.85rem', cursor: 'pointer', transition: 'all 0.2s',
                border: statusFilter === s ? 'none' : '1px solid #e2e8f0',
                backgroundColor: statusFilter === s
                  ? (s === '위험' ? '#ef4444' : s === '관찰' ? '#f59e0b' : s === '안정' ? '#10b981' : '#3b82f6')
                  : '#fff',
                color: statusFilter === s ? '#fff' : '#64748b',
              }}>
                {s} ({s === '전체' ? patients.length : patients.filter(p => p.status === s).length})
              </button>
            ))}
          </div>
          <span style={{ color: '#94a3b8', fontSize: '0.85rem', whiteSpace: 'nowrap' }}>
            총 {filteredPatients.length}명
          </span>
        </div>

        <div className="patient-grid">
          {paginatedPatients.length > 0 ? paginatedPatients.map((patient) => (
            <div key={patient.id} style={{
              backgroundColor: '#ffffff', borderRadius: '16px', padding: '24px',
              boxShadow: '0 4px 20px rgba(0, 0, 0, 0.05)', display: 'flex', flexDirection: 'column',
              transition: 'transform 0.2s ease, boxShadow 0.2s ease',
            }}
              onMouseEnter={(e) => { e.currentTarget.style.transform = 'translateY(-5px)'; e.currentTarget.style.boxShadow = '0 8px 25px rgba(0, 0, 0, 0.1)'; }}
              onMouseLeave={(e) => { e.currentTarget.style.transform = 'translateY(0)'; e.currentTarget.style.boxShadow = '0 4px 20px rgba(0, 0, 0, 0.05)'; }}
            >
              <div style={{ display: 'flex', gap: '20px', marginBottom: '20px' }}>
                {/* 프로필 사진 */}
                <div style={{
                  width: '80px', height: '80px', borderRadius: '12px',
                  border: '2px solid #e2e8f0', display: 'flex', alignItems: 'center',
                  justifyContent: 'center', backgroundColor: '#f8fafc', flexShrink: 0, overflow: 'hidden',
                  position: 'relative',
                }}>
                  {patient.imageUrl ? (
                    <img src={patient.imageUrl} alt={patient.name} style={{ width: '100%', height: '100%', objectFit: 'cover' }} />
                  ) : (
                    <User size={40} color="#94a3b8" />
                  )}
                  {/* 얼굴 DB 등록 뱃지 */}
                  {patient.face_db_name && (
                    <div style={{
                      position: 'absolute', bottom: 0, right: 0,
                      width: '22px', height: '22px', borderRadius: '50%',
                      backgroundColor: '#10b981', display: 'flex', alignItems: 'center', justifyContent: 'center',
                      border: '2px solid #fff',
                    }} title="얼굴 인식 등록됨">
                      <ScanFace size={12} color="#fff" />
                    </div>
                  )}
                </div>

                {/* 환자 기본 정보 */}
                <div style={{ flex: 1, display: 'flex', flexDirection: 'column', paddingBottom: '4px' }}>
                  <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'flex-start', marginBottom: '8px' }}>
                    <h2 style={{ margin: 0, fontSize: '1.4rem', color: '#1e293b', fontWeight: '700' }}>
                      <span style={{ color: '#64748b', fontSize: '1.1rem', marginRight: '6px' }}>[{patient.room}]</span>
                      {patient.name}
                    </h2>
                    <div style={{
                      display: 'flex', alignItems: 'center', gap: '4px',
                      padding: '4px 10px', borderRadius: '20px', fontSize: '0.85rem', fontWeight: 'bold',
                      backgroundColor: patient.status === '위험' ? '#fee2e2' : patient.status === '관찰' ? '#fef3c7' : '#dcfce7',
                      color: patient.status === '위험' ? '#ef4444' : patient.status === '관찰' ? '#f59e0b' : '#10b981',
                      border: `1px solid ${patient.status === '위험' ? '#fca5a5' : patient.status === '관찰' ? '#fcd34d' : '#6ee7b7'}`
                    }}>
                      {patient.status === '위험' && <AlertCircle size={14} />}
                      {patient.status === '안정' && <CheckCircle size={14} />}
                      {patient.status}
                    </div>
                  </div>

                  <div style={{ display: 'flex', gap: '12px', color: '#64748b', fontSize: '0.9rem', marginBottom: '8px' }}>
                    <div style={{ display: 'flex', alignItems: 'center', gap: '4px' }}>
                      <Stethoscope size={14} /> 담당의: {patient.doctor}
                    </div>
                    <div style={{ display: 'flex', alignItems: 'center', gap: '4px' }}>
                      <Syringe size={14} /> 간호사: {patient.nurse}
                    </div>
                  </div>

                  <div style={{ display: 'flex', alignItems: 'center', gap: '8px', color: '#64748b', fontSize: '0.9rem' }}>
                    <Calendar size={14} /> {patient.admissionDate} <span style={{ fontWeight: 'bold', color: '#3b82f6' }}>({patient.dDay})</span>
                  </div>
                </div>
              </div>

              <div style={{ display: 'flex', flexWrap: 'wrap', gap: '6px', marginBottom: '20px' }}>
                {patient.tags && patient.tags.map((tag, idx) => (
                  <span key={idx} style={{
                    padding: '4px 10px', backgroundColor: '#f1f5f9', color: '#475569',
                    borderRadius: '6px', fontSize: '0.8rem', fontWeight: '500'
                  }}>
                    {tag}
                  </span>
                ))}
              </div>

              {role === 'admin' && (
                <div style={{ marginTop: 'auto', display: 'flex', justifyContent: 'flex-end' }}>
                  <button style={{
                    display: 'flex', alignItems: 'center', gap: '8px',
                    padding: '10px 16px', backgroundColor: '#f1f5f9', color: '#475569',
                    border: '1px solid #cbd5e1', borderRadius: '8px', fontSize: '0.95rem',
                    fontWeight: '600', cursor: 'pointer', transition: 'all 0.2s ease',
                  }}
                    onMouseEnter={(e) => { e.currentTarget.style.backgroundColor = '#e2e8f0'; e.currentTarget.style.color = '#0f172a'; }}
                    onMouseLeave={(e) => { e.currentTarget.style.backgroundColor = '#f1f5f9'; e.currentTarget.style.color = '#475569'; }}
                    onClick={() => handleOpenModal('edit', patient)}
                  >
                    <Edit2 size={16} />
                    환자 정보 수정
                  </button>
                </div>
              )}
            </div>
          )) : (
            <div style={{ gridColumn: '1 / -1', textAlign: 'center', padding: '60px', color: '#94a3b8', fontSize: '1rem' }}>
              검색 결과가 없습니다.
            </div>
          )}
        </div>

        {/* 페이지네이션 */}
        {totalPages > 1 && (
          <div style={{ display: 'flex', justifyContent: 'center', alignItems: 'center', gap: '8px', marginTop: '32px', flexWrap: 'wrap' }}>
            <button onClick={() => setCurrentPage(p => Math.max(1, p - 1))} disabled={currentPage === 1} style={{
              padding: '8px 16px', borderRadius: '8px', border: '1px solid #e2e8f0',
              backgroundColor: currentPage === 1 ? '#f8fafc' : '#fff',
              color: currentPage === 1 ? '#cbd5e1' : '#475569',
              cursor: currentPage === 1 ? 'not-allowed' : 'pointer', fontWeight: '600',
            }}>이전</button>

            {Array.from({ length: totalPages }, (_, i) => i + 1)
              .filter(n => n === 1 || n === totalPages || Math.abs(n - currentPage) <= 2)
              .reduce((acc, n, idx, arr) => {
                if (idx > 0 && n - arr[idx - 1] > 1) acc.push('...');
                acc.push(n);
                return acc;
              }, [])
              .map((item, idx) =>
                item === '...'
                  ? <span key={`ellipsis-${idx}`} style={{ color: '#94a3b8', padding: '0 4px' }}>…</span>
                  : <button key={item} onClick={() => setCurrentPage(item)} style={{
                    padding: '8px 14px', borderRadius: '8px',
                    border: currentPage === item ? 'none' : '1px solid #e2e8f0',
                    backgroundColor: currentPage === item ? '#3b82f6' : '#fff',
                    color: currentPage === item ? '#fff' : '#475569',
                    fontWeight: '600', cursor: 'pointer',
                  }}>{item}</button>
              )
            }

            <button onClick={() => setCurrentPage(p => Math.min(totalPages, p + 1))} disabled={currentPage === totalPages} style={{
              padding: '8px 16px', borderRadius: '8px', border: '1px solid #e2e8f0',
              backgroundColor: currentPage === totalPages ? '#f8fafc' : '#fff',
              color: currentPage === totalPages ? '#cbd5e1' : '#475569',
              cursor: currentPage === totalPages ? 'not-allowed' : 'pointer', fontWeight: '600',
            }}>다음</button>
          </div>
        )}
      </main>

      {/* Modal */}
      {isModalOpen && (
        <div style={{
          position: 'fixed', top: 0, left: 0, right: 0, bottom: 0,
          backgroundColor: 'rgba(0, 0, 0, 0.5)',
          display: 'flex', alignItems: 'center', justifyContent: 'center',
          zIndex: 1000, backdropFilter: 'blur(4px)', padding: '20px'
        }}>
          <div style={{
            backgroundColor: '#fff', padding: '30px', borderRadius: '16px',
            width: '100%', maxWidth: '620px', boxShadow: '0 20px 25px -5px rgba(0, 0, 0, 0.1)',
            maxHeight: '90vh', overflowY: 'auto'
          }}>
            <h2 style={{ margin: '0 0 20px 0', color: '#1e293b', fontSize: '1.5rem' }}>
              {modalMode === 'add' ? '새 환자 추가' : '환자 정보 수정'}
            </h2>

            <form onSubmit={handleSubmit} style={{ display: 'flex', flexDirection: 'column', gap: '16px' }}>

              {/* ── 프로필 사진 (대표 사진) ── */}
              <div>
                <label style={formLabelStyle}>프로필 사진 (대표 사진)</label>
                <div style={{ display: 'flex', alignItems: 'center', gap: '16px' }}>
                  <input type="file" accept="image/*" ref={fileInputRef} onChange={handleImageUpload} style={{ display: 'none' }} />
                  <div
                    onClick={handleImageClick}
                    style={{
                      width: '90px', height: '90px', borderRadius: '12px',
                      border: '2px dashed #cbd5e1', backgroundColor: '#f8fafc',
                      display: 'flex', alignItems: 'center', justifyContent: 'center',
                      cursor: 'pointer', overflow: 'hidden', position: 'relative',
                      flexShrink: 0, transition: 'border-color 0.2s ease',
                    }}
                    onMouseEnter={(e) => e.currentTarget.style.borderColor = '#3b82f6'}
                    onMouseLeave={(e) => e.currentTarget.style.borderColor = '#cbd5e1'}
                  >
                    {formData.imageUrl ? (
                      <img src={formData.imageUrl} alt="Profile" style={{ width: '100%', height: '100%', objectFit: 'cover' }} />
                    ) : (
                      <div style={{ display: 'flex', flexDirection: 'column', alignItems: 'center', color: '#94a3b8' }}>
                        <CameraIcon size={24} />
                        <span style={{ fontSize: '0.7rem', marginTop: '4px' }}>사진 등록</span>
                      </div>
                    )}
                    {formData.imageUrl && (
                      <div style={{
                        position: 'absolute', bottom: 0, width: '100%', height: '28px',
                        backgroundColor: 'rgba(0,0,0,0.5)', display: 'flex', alignItems: 'center',
                        justifyContent: 'center', color: '#fff', fontSize: '0.7rem'
                      }}>
                        변경
                      </div>
                    )}
                  </div>
                  <p style={{ fontSize: '0.82rem', color: '#94a3b8', lineHeight: 1.5 }}>
                    환자 카드에 표시되는 대표 사진입니다.<br />
                    클릭하여 이미지를 선택하세요.
                  </p>
                </div>
              </div>

              {/* ── 얼굴 인식 DB 등록 ── */}
              <div style={{ borderTop: '1px solid #e2e8f0', paddingTop: '16px' }}>
                <div style={{ display: 'flex', alignItems: 'center', gap: '8px', marginBottom: '6px' }}>
                  <ScanFace size={16} color="#6366f1" />
                  <label style={{ ...formLabelStyle, marginBottom: 0, color: '#6366f1' }}>
                    얼굴 인식 DB 등록 <span style={{ fontWeight: 400, color: '#94a3b8' }}>(선택 · 5장 이상 권장)</span>
                  </label>
                </div>
                <p style={{ fontSize: '0.82rem', color: '#94a3b8', marginBottom: '10px', lineHeight: 1.5 }}>
                  다양한 각도의 얼굴 사진을 업로드하면 CCTV 자동 신원 확인에 활용됩니다.
                </p>

                {/* 현재 등록 상태 */}
                {formData.face_db_name && facePhotos.length === 0 && (
                  <div style={{
                    display: 'flex', alignItems: 'center', gap: '6px', marginBottom: '10px',
                    padding: '6px 12px', backgroundColor: '#f0fdf4', border: '1px solid #bbf7d0',
                    borderRadius: '8px', fontSize: '0.83rem', color: '#16a34a',
                  }}>
                    <CheckCircle size={14} />
                    현재 등록됨: <strong>{formData.face_db_name}</strong>
                    &nbsp;— 새 사진을 추가하면 덮어씁니다.
                  </div>
                )}

                {/* 사진 추가 버튼 */}
                <div
                  onClick={() => facePhotosInputRef.current?.click()}
                  style={{
                    border: '2px dashed #c7d2fe', borderRadius: '10px', padding: '14px',
                    textAlign: 'center', cursor: 'pointer', backgroundColor: '#f5f3ff',
                    transition: 'border-color 0.2s ease, background-color 0.2s ease',
                  }}
                  onMouseEnter={(e) => { e.currentTarget.style.borderColor = '#6366f1'; e.currentTarget.style.backgroundColor = '#eef2ff'; }}
                  onMouseLeave={(e) => { e.currentTarget.style.borderColor = '#c7d2fe'; e.currentTarget.style.backgroundColor = '#f5f3ff'; }}
                >
                  <input
                    type="file" multiple accept="image/*"
                    ref={facePhotosInputRef} onChange={handleFacePhotosChange}
                    style={{ display: 'none' }}
                  />
                  <div style={{ marginBottom: '4px' }}><ScanFace size={20} color="#6366f1" /></div>
                  <p style={{ margin: '4px 0 0', fontSize: '0.85rem', color: '#6366f1', fontWeight: '500' }}>
                    클릭하여 사진 추가 {facePhotos.length > 0 && `(${facePhotos.length}장 선택됨)`}
                  </p>
                </div>

                {/* 미리보기 */}
                {facePhotos.length > 0 && (
                  <div style={{ display: 'flex', flexWrap: 'wrap', gap: '8px', marginTop: '10px' }}>
                    {facePhotos.map((f, i) => (
                      <div key={i} style={{ position: 'relative' }}>
                        <img
                          src={URL.createObjectURL(f)}
                          alt=""
                          style={{ width: '64px', height: '64px', objectFit: 'cover', borderRadius: '8px', border: '2px solid #c7d2fe', display: 'block' }}
                        />
                        <button
                          type="button"
                          onClick={() => handleFacePhotoRemove(i)}
                          style={{
                            position: 'absolute', top: '-6px', right: '-6px',
                            width: '18px', height: '18px', borderRadius: '50%',
                            backgroundColor: '#ef4444', color: '#fff', border: 'none',
                            cursor: 'pointer', fontSize: '11px', lineHeight: '18px',
                            display: 'flex', alignItems: 'center', justifyContent: 'center',
                            padding: 0,
                          }}
                        >
                          ×
                        </button>
                      </div>
                    ))}
                  </div>
                )}

                {facePhotos.length > 0 && facePhotos.length < 3 && (
                  <p style={{ fontSize: '0.8rem', color: '#f59e0b', marginTop: '6px' }}>
                    최소 3장 필요 (얼굴이 선명하게 찍힌 사진이어야 합니다)
                  </p>
                )}
              </div>

              {/* ── 기본 정보 필드 ── */}
              <div style={{ borderTop: '1px solid #e2e8f0', paddingTop: '16px', display: 'flex', flexDirection: 'column', gap: '16px' }}>
                <div className="form-row" style={{ display: 'flex', gap: '12px' }}>
                  <div style={{ flex: 1 }}>
                    <label style={formLabelStyle}>호수</label>
                    <input required name="room" value={formData.room} onChange={handleChange} placeholder="예: 301호" style={formInputStyle} />
                  </div>
                  <div style={{ flex: 1 }}>
                    <label style={formLabelStyle}>이름</label>
                    <input required name="name" value={formData.name} onChange={handleChange} placeholder="환자 이름" style={formInputStyle} />
                  </div>
                </div>

                <div className="form-row" style={{ display: 'flex', gap: '12px' }}>
                  <div style={{ flex: 1 }}>
                    <label style={formLabelStyle}>담당의</label>
                    <select 
                      required 
                      name="doctor_id" 
                      value={formData.doctor_id} 
                      onChange={handleChange} 
                      style={formInputStyle}
                    >
                      <option value="">담당의 선택</option>
                      {doctorsList.map((doc) => (
                        <option key={doc.id} value={doc.id}>{doc.name}</option>
                      ))}
                    </select>
                  </div>
                  <div style={{ flex: 1 }}>
                    <label style={formLabelStyle}>담당 간호사</label>
                    <select 
                      required 
                      name="nurse" 
                      value={formData.nurse} 
                      onChange={handleChange} 
                      style={formInputStyle}
                    >
                      <option value="">간호사 선택</option>
                      {nursesList.map((nurseName) => (
                        <option key={nurseName} value={nurseName}>{nurseName}</option>
                      ))}
                    </select>
                  </div>
                </div>

                <div className="form-row" style={{ display: 'flex', gap: '12px' }}>
                  <div style={{ flex: 1 }}>
                    <label style={formLabelStyle}>입원 날짜</label>
                    <input required type="date" name="admissionDate" value={formData.admissionDate} onChange={handleChange} style={formInputStyle} />
                  </div>
                  <div style={{ flex: 1 }}>
                    <label style={formLabelStyle}>상태</label>
                    <select name="status" value={formData.status} onChange={handleChange} style={formInputStyle}>
                      <option value="안정">안정</option>
                      <option value="관찰">관찰</option>
                      <option value="위험">위험</option>
                    </select>
                  </div>
                </div>

                <div>
                  <label style={formLabelStyle}>기간 표시 (예: D+16)</label>
                  <input required name="dDay" value={formData.dDay} onChange={handleChange} placeholder="D+0" style={formInputStyle} />
                </div>

                <div>
                  <label style={formLabelStyle}>특이사항 태그 (쉼표로 구분)</label>
                  <input name="tags" value={formData.tags} onChange={handleChange} placeholder="당뇨, 식이조절" style={formInputStyle} />
                </div>
              </div>

              <div style={{ display: 'flex', marginTop: '10px', justifyContent: 'space-between' }}>
                <div>
                  {modalMode === 'edit' && (
                    <button type="button" onClick={handleDelete} style={{
                      padding: '10px 16px', border: '1px solid #fecaca', backgroundColor: '#fee2e2',
                      color: '#ef4444', borderRadius: '8px', cursor: 'pointer', fontWeight: '500'
                    }}>삭제하기</button>
                  )}
                </div>
                <div style={{ display: 'flex', gap: '10px' }}>
                  <button type="button" onClick={handleCloseModal} disabled={isSubmitting} style={{
                    padding: '10px 16px', border: '1px solid #cbd5e1', backgroundColor: '#fff',
                    borderRadius: '8px', cursor: 'pointer', fontWeight: '500', color: '#475569'
                  }}>취소</button>
                  <button type="submit" disabled={isSubmitting} style={{
                    padding: '10px 20px', border: 'none',
                    backgroundColor: isSubmitting ? '#93c5fd' : '#3b82f6',
                    color: '#fff', borderRadius: '8px', cursor: isSubmitting ? 'not-allowed' : 'pointer', fontWeight: '500'
                  }}>
                    {isSubmitting ? '저장 중...' : (modalMode === 'add' ? '추가하기' : '저장하기')}
                  </button>
                </div>
              </div>
            </form>
          </div>
        </div>
      )}

      <style dangerouslySetInnerHTML={{__html: `
        body { background-color: #f5f7fa !important; color: #333 !important; }
        @media (max-width: 768px) {
          .list-page-header { flex-direction: column !important; align-items: flex-start !important; gap: 12px !important; margin-bottom: 20px !important; }
          .list-page-header h1 { font-size: 1.4rem !important; }
          .form-row { flex-direction: column !important; }
        }
        @media (max-width: 480px) {
          .list-page-header h1 { font-size: 1.2rem !important; }
        }
      `}} />
    </div>
  );
}

const formLabelStyle = {
  display: 'block',
  marginBottom: '6px',
  fontSize: '0.85rem',
  color: '#475569',
  fontWeight: '600'
};

const formInputStyle = {
  width: '100%',
  padding: '10px',
  border: '1px solid #cbd5e1',
  borderRadius: '6px',
  fontSize: '0.95rem',
  outline: 'none',
  boxSizing: 'border-box'
};
