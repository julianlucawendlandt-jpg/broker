// A folder to upload (spec 7.3, builder spec 7.5): a drop zone and a folder picker. The files
// get paths relative to the folder; a folder without a root manifest.toml is refused here,
// before any request.
import { useState, type DragEvent } from 'react';

import type { UploadFile } from '../api/service';
import { folderFiles, MANIFEST, NO_MANIFEST } from '../domain/upload';

export interface FolderPickerProps {
  /** The picker's accessible name. */
  label: string;
  prompt: string;
  /** The chosen files (empty: none, or refused). */
  files: readonly UploadFile[];
  onChoose: (files: UploadFile[]) => void;
}

/** Every file below the dropped entries, with its path from the drop (folder name first). */
async function droppedFiles(e: DragEvent): Promise<UploadFile[]> {
  const out: UploadFile[] = [];
  async function walk(entry: FileSystemEntry): Promise<void> {
    if (entry.isFile) {
      const file = await new Promise<File>((resolve, reject) =>
        (entry as FileSystemFileEntry).file(resolve, reject),
      );
      out.push({ path: entry.fullPath, file });
      return;
    }
    const reader = (entry as FileSystemDirectoryEntry).createReader();
    for (;;) {
      const batch = await new Promise<FileSystemEntry[]>((resolve, reject) =>
        reader.readEntries(resolve, reject),
      );
      if (batch.length === 0) return;
      for (const child of batch) await walk(child);
    }
  }
  const entries = [...e.dataTransfer.items]
    .map((item) => item.webkitGetAsEntry())
    .filter((entry): entry is FileSystemEntry => entry !== null);
  for (const entry of entries) await walk(entry);
  return out;
}

export function FolderPicker({ label, prompt, files, onChoose }: FolderPickerProps) {
  const [refused, setRefused] = useState(false);
  const [over, setOver] = useState(false);

  function choose(chosen: UploadFile[]) {
    const relative = folderFiles(chosen);
    setRefused(relative === null);
    onChoose(relative ?? []);
  }

  function onDrop(e: DragEvent) {
    e.preventDefault();
    setOver(false);
    void droppedFiles(e).then(choose);
  }

  const bytes = files.reduce((n, f) => n + f.file.size, 0);
  return (
    <>
      <div
        className={over ? 'dropzone over' : 'dropzone'}
        onDragOver={(e) => {
          e.preventDefault();
          setOver(true);
        }}
        onDragLeave={() => setOver(false)}
        onDrop={onDrop}
      >
        <p>{prompt}</p>
        <input
          type="file"
          multiple
          aria-label={label}
          ref={(el) => el?.setAttribute('webkitdirectory', '')}
          onChange={(e) =>
            choose(
              [...(e.target.files ?? [])].map((file) => ({
                path: file.webkitRelativePath || file.name,
                file,
              })),
            )
          }
        />
      </div>
      {refused ? (
        <p className="field-error" role="alert">
          {NO_MANIFEST}
        </p>
      ) : null}
      {files.length > 0 ? (
        <p className="note">
          {files.length} files, {bytes} bytes, with {MANIFEST} at the root.
        </p>
      ) : null}
    </>
  );
}
