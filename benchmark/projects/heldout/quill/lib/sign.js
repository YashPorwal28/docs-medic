import { createHmac } from 'node:crypto';

export const sign = (body, secret) =>
  `sha256=${createHmac('sha256', secret).update(body).digest('hex')}`;
