// Multipart uploads with progress (spec 4.4, builder spec 4.2): XMLHttpRequest is the one
// browser API that reports upload progress. Dataset, fixture, discovery data and zip uploads
// all use it.
import { toApiError } from './problem';
import type { OnProgress } from './service';

/** One multipart part: a file sent under the form field `field`, named `filename`. */
export interface Part {
  field: string;
  filename: string;
  file: Blob;
}

function parseBody(text: string): unknown {
  try {
    return JSON.parse(text) as unknown;
  } catch {
    return text;
  }
}

/**
 * Send `parts` to `url` as multipart/form-data with `method`; the parsed body of a 2xx answer.
 * `onProgress(sent, total)` follows the request body in bytes, with a last call sent === total
 * once the server answered (total = the files' sizes if the browser reported no progress). Any
 * other answer rejects with its ApiError, a failed connection with NETWORK.
 */
export function sendMultipart(
  method: 'POST' | 'PUT',
  url: string,
  parts: Part[],
  onProgress?: OnProgress,
) {
  return new Promise<unknown>((resolve, reject) => {
    const form = new FormData();
    for (const { field, filename, file } of parts) form.append(field, file, filename);
    let total = parts.reduce((sum, { file }) => sum + file.size, 0);
    const xhr = new XMLHttpRequest();
    xhr.open(method, url);
    xhr.upload.onprogress = (e) => {
      if (!e.lengthComputable) return;
      total = e.total;
      onProgress?.(e.loaded, e.total);
    };
    xhr.onload = () => {
      const body = parseBody(xhr.responseText);
      if (xhr.status >= 200 && xhr.status < 300) {
        onProgress?.(total, total);
        resolve(body);
      } else {
        reject(toApiError(body, xhr.status));
      }
    };
    xhr.onerror = () => reject(toApiError(new TypeError('the upload could not be sent')));
    xhr.send(form);
  });
}
