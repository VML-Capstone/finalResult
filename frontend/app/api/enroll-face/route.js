import { NextResponse } from 'next/server';

export async function POST(request) {
  const formData = await request.formData();
  const enrollServerUrl = process.env.ENROLL_SERVER_URL || 'http://localhost:8000';

  try {
    const res = await fetch(`${enrollServerUrl}/enroll`, {
      method: 'POST',
      body: formData,
    });

    const data = await res.json();

    if (!res.ok) {
      return NextResponse.json(data, { status: res.status });
    }

    return NextResponse.json(data);
  } catch (err) {
    return NextResponse.json(
      { detail: `얼굴 등록 서버 연결 실패: ${err.message}` },
      { status: 503 }
    );
  }
}
