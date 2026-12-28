import React from 'react';

import { grabSnapshot } from '../../api/ocr';

export type FrameGrab = {
  // Object URL of the last frame grabbed; empty before the first one.
  frameUrl: string;
  isGrabbing: boolean;
  // Grabs a full frame of the channel's live stream. Rejects when the backend cannot.
  grab: (channel: string) => Promise<void>;
};

// The stream frame a region is drawn on, shared by the watch form and the capture form.
export function useFrameGrab(): FrameGrab {
  const [frameUrl, setFrameUrl] = React.useState('');
  const [isGrabbing, setIsGrabbing] = React.useState(false);

  // Object URLs hold the image in memory until revoked.
  React.useEffect(() => {
    return () => {
      if (frameUrl) {
        URL.revokeObjectURL(frameUrl);
      }
    };
  }, [frameUrl]);

  const grab = React.useCallback(async (channel: string) => {
    setIsGrabbing(true);
    try {
      const blob = await grabSnapshot(channel);
      setFrameUrl(URL.createObjectURL(blob));
    } finally {
      setIsGrabbing(false);
    }
  }, []);

  return { frameUrl, isGrabbing, grab };
}
