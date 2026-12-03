/**
 * Settings > Camera: an external camera can be kept for the captures (plate
 * detection, finish photos, layer timelapse) while the live view shows the
 * printer's own camera.
 */

import { describe, it, expect, beforeEach } from 'vitest';
import { screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { http, HttpResponse } from 'msw';
import { render } from '../utils';
import { server } from '../mocks/server';
import { setAuthToken } from '../../api/client';
import { SettingsPage } from '../../pages/SettingsPage';

const PRINTER = {
  id: 7,
  name: 'Bench',
  serial_number: 'TEST123',
  ip_address: '192.168.1.100',
  access_code: 'XXXX',
  model: 'X1C',
  location: null,
  nozzle_count: 1,
  is_active: true,
  auto_archive: true,
  external_camera_url: 'http://192.168.1.50:8081/',
  external_camera_type: 'snapshot',
  external_camera_enabled: true,
  external_camera_snapshot_url: null,
  external_camera_live_view: true,
  camera_rotation: 0,
  plate_detection_enabled: true,
  created_at: '2026-01-01T00:00:00Z',
  updated_at: '2026-01-01T00:00:00Z',
};

let patches: Record<string, unknown>[];

function setup(printer: Record<string, unknown> = PRINTER) {
  server.use(
    http.get('/api/v1/printers/', () => HttpResponse.json([printer])),
    http.patch('/api/v1/printers/7', async ({ request }) => {
      const body = (await request.json()) as Record<string, unknown>;
      patches.push(body);
      return HttpResponse.json({ ...printer, ...body });
    }),
  );
}

async function openCamera() {
  render(<SettingsPage />);
  await userEvent.setup().click(await screen.findByLabelText('Camera settings: Bench'));
  return (await screen.findByLabelText('Use the external camera for the live view')) as HTMLInputElement;
}

beforeEach(() => {
  window.history.replaceState({}, '', '/?tab=camera');
  setAuthToken(null);
  patches = [];
});

describe('external camera live view toggle', () => {
  it('is on by default and turning it off saves the printer camera for the live view', async () => {
    setup();
    const toggle = await openCamera();

    expect(toggle.checked).toBe(true);
    await userEvent.setup().click(toggle);

    await waitFor(() => expect(patches).toContainEqual({ external_camera_live_view: false }));
  });

  it('shows a printer set to its own camera as off, and turns it back on', async () => {
    setup({ ...PRINTER, external_camera_live_view: false });
    const toggle = await openCamera();

    expect(toggle.checked).toBe(false);
    await userEvent.setup().click(toggle);

    await waitFor(() => expect(patches).toContainEqual({ external_camera_live_view: true }));
  });
});
