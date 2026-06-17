import { NextResponse } from 'next/server';

export async function POST(request) {
  const formData = await request.formData();
  const file = formData.get('file');
  const patientId = formData.get('patientId');

  if (!file || !patientId) {
    return NextResponse.json({ error: 'file과 patientId가 필요합니다' }, { status: 400 });
  }

  const pipelineUrl  = process.env.PIPELINE_SERVER_URL  || 'http://localhost:5001';
  const publicUrl    = process.env.PIPELINE_PUBLIC_URL   || pipelineUrl;

  const fd = new FormData();
  fd.append('file', file);
  fd.append('patientId', patientId);
  fd.append('server_url', publicUrl);

  const res = await fetch(`${pipelineUrl}/api/upload-photo`, { method: 'POST', body: fd });
  if (!res.ok) {
    const err = await res.text();
    return NextResponse.json({ error: err }, { status: res.status });
  }

  const { url } = await res.json();
  return NextResponse.json({ url });
}
