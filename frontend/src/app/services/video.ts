
import { Injectable } from '@angular/core';
import {
  HttpErrorResponse,
  HttpClient,
  HttpEvent,
  HttpHeaders,
  HttpRequest
} from '@angular/common/http';

import { Observable } from 'rxjs';
import { environment } from '../../environments/environment';

export function movieMakerErrorMessage(error: unknown, fallback: string): string {
  if (error instanceof HttpErrorResponse) {
    const body: unknown = error.error;
    if (
      typeof body === 'object' &&
      body !== null &&
      !(body instanceof SyntaxError) &&
      'message' in body &&
      typeof body.message === 'string'
    ) {
      return body.message;
    }
    if (typeof body === 'string' && body.trim()) {
      try {
        const parsed: unknown = JSON.parse(body);
        if (
          typeof parsed === 'object' &&
          parsed !== null &&
          'message' in parsed &&
          typeof parsed.message === 'string'
        ) {
          return parsed.message;
        }
      } catch {
        return body;
      }
    }
    return fallback;
  }
  return error instanceof Error ? error.message : fallback;
}

@Injectable({
  providedIn: 'root'
})
export class VideoService {

  readonly API_URL = `${environment.apiUrl}/videos`;
  readonly MOVIE_MAKER_URL = `${environment.apiUrl}/movie-maker`;

  constructor(private http: HttpClient) {}

  uploadVideo(file: File): Observable<HttpEvent<any>> {
    const formData = new FormData();

    formData.append('video', file);

    const request = new HttpRequest(
      'POST',
      `${this.API_URL}/upload`,
      formData,
      {
        reportProgress: true
      }
    );

    return this.http.request(request);
  }

  processVideo(
    filename: string,
    options: { analysisMode?: 'fast_visual' | 'transcript_aware'; editingStyle?: 'clean' | 'cinematic' | 'social' } = {}
  ): Observable<any> {
    return this.http.post(
      `${this.API_URL}/process/${encodeURIComponent(filename)}`,
      {
        analysisMode: options.analysisMode || 'fast_visual',
        editingStyle: options.editingStyle || 'clean'
      }
    );
  }

  processVideoUrl(
    url: string,
    options: { analysisMode?: 'fast_visual' | 'transcript_aware'; editingStyle?: 'clean' | 'cinematic' | 'social' } = {}
  ): Observable<any> {
    return this.http.post(
      `${this.API_URL}/process-url`,
      {
        url,
        analysisMode: options.analysisMode || 'fast_visual',
        editingStyle: options.editingStyle || 'clean'
      }
    );
  }

  getClipUrl(url: string): string {
    if (!url) return '';

    if (/^https?:\/\//i.test(url)) {
      return url;
    }

    const cleanPath = url.replace(/^\/+/, '');

    if (cleanPath.startsWith('api/videos/')) {
      return `${environment.apiUrl.replace(/\/api$/, '')}/${cleanPath}`;
    }

    return `${this.API_URL}/${cleanPath}`;
  }

  getDownloadUrl(url: string): string {
    return this.getClipUrl(url);
  }

  downloadAllClips(jobId: string): Observable<Blob> {
    return this.http.get(
      `${this.API_URL}/download/${encodeURIComponent(jobId)}`,
      {
        responseType: 'blob'
      }
    );
  }

  initMovieUpload(file: File): Observable<any> {
    return this.http.post(`${this.MOVIE_MAKER_URL}/upload/init`, {
      fileName: file.name,
      size: file.size,
      mimeType: file.type
    });
  }

  getMovieUploadStatus(uploadId: string): Observable<any> {
    return this.http.get(
      `${this.MOVIE_MAKER_URL}/upload/${encodeURIComponent(uploadId)}/status`
    );
  }

  uploadMovieChunk(
    uploadId: string,
    index: number,
    chunk: Blob,
    sha256: string
  ): Observable<HttpEvent<any>> {
    const request = new HttpRequest(
      'POST',
      `${this.MOVIE_MAKER_URL}/upload/chunk`,
      chunk,
      {
        headers: new HttpHeaders({
          'Content-Type': 'application/octet-stream',
          'X-Chunk-SHA256': sha256,
          'X-Upload-Id': uploadId,
          'X-Chunk-Index': String(index)
        }),
        reportProgress: true
      }
    );
    return this.http.request(request);
  }

  completeMovieUpload(uploadId: string): Observable<any> {
    return this.http.post(`${this.MOVIE_MAKER_URL}/upload/complete`, { uploadId });
  }

  startMovieJob(options: {
    uploadId: string;
    durationMinutes: 10 | 15;
    quality: 'standard' | 'high';
    audioMode: 'original' | 'muted' | 'licensed-music';
    copyrightSafe: boolean;
    analysisMode: 'fast_visual' | 'transcript_aware';
    editingStyle: 'clean' | 'cinematic' | 'social';
  }): Observable<any> {
    return this.http.post(`${this.MOVIE_MAKER_URL}/process`, options);
  }

  getMovieJobStatus(jobId: string): Observable<any> {
    return this.http.get(
      `${this.MOVIE_MAKER_URL}/process/${encodeURIComponent(jobId)}/status`
    );
  }

  getMovieDownloadUrl(jobId: string, download = false): string {
    const url = `${this.MOVIE_MAKER_URL}/download/${encodeURIComponent(jobId)}`;
    return download ? `${url}?download=1` : url;
  }
}