
import cors from 'cors';
import type { RequestHandler } from 'express';

const allowedOrigins = new Set([
  'https://clipfroge-ai.netlify.app',
  'http://localhost:4200',
  'http://127.0.0.1:4200'
]);

const netlifyDeployPreviewOrigin =
  /^https:\/\/[a-z0-9](?:[a-z0-9-]*[a-z0-9])?--clipfroge-ai\.netlify\.app$/i;

function isAllowedOrigin(origin: string): boolean {
  if (allowedOrigins.has(origin)) {
    return true;
  }

  if (netlifyDeployPreviewOrigin.test(origin)) {
    return true;
  }

  try {
    const url = new URL(origin);

    // Allow Angular frontend on local IPv4 network.
    const isLocalNetworkIP =
      /^192\.168\.\d{1,3}\.\d{1,3}$/.test(url.hostname) ||
      /^10\.\d{1,3}\.\d{1,3}\.\d{1,3}$/.test(url.hostname) ||
      /^172\.(1[6-9]|2\d|3[01])\.\d{1,3}\.\d{1,3}$/.test(url.hostname);

    return (
      isLocalNetworkIP &&
      url.protocol === 'http:' &&
      url.port === '4200'
    );
  } catch {
    return false;
  }
}

export const corsMiddleware: RequestHandler = cors({
  origin: (origin, callback) => {
    if (!origin || isAllowedOrigin(origin)) {
      return callback(null, true);
    }

    return callback(new Error('Origin is not allowed.'));
  },

  methods: [
    'GET',
    'POST',
    'PUT',
    'PATCH',
    'DELETE',
    'OPTIONS'
  ],

  allowedHeaders: [
    'Content-Type',
    'Authorization',
    'X-Requested-With',
    'X-Upload-Id',
    'X-Chunk-Index',
    'X-Chunk-SHA256'
  ],

  optionsSuccessStatus: 204,
  credentials: true,
  maxAge: 86400
});

export const rejectDisallowedOrigins: RequestHandler = (
  req,
  res,
  next
) => {
  const origin = req.get('Origin');

  if (origin && !isAllowedOrigin(origin)) {
    return res.status(403).json({
      success: false,
      message: 'Origin is not allowed.'
    });
  }

  next();
};
