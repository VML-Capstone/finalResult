import { NextResponse } from 'next/server';

const PIPELINE_URL = process.env.PIPELINE_SERVER_URL || 'http://localhost:5001';

export async function POST(request) {
  try {
    const body = await request.json();
    const res = await fetch(`${PIPELINE_URL}/push/unsubscribe`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body),
    });
    const data = await res.json();
    return NextResponse.json(data, { status: res.status });
  } catch (e) {
    console.error('[push/unsubscribe]', e);
    return NextResponse.json({ error: e.message }, { status: 500 });
  }
}
