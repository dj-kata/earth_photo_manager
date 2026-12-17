import React from 'react';
import { Audio, Composition, registerRoot, staticFile, useCurrentFrame } from 'remotion';
import '@fontsource-variable/noto-sans-jp/index.css';
import '@fontsource-variable/noto-serif-jp/index.css';
import '@fontsource-variable/manrope/index.css';
import { Film, previewFrames, NFRAMES } from './film';
const Preview = () => <Film frame={previewFrames[useCurrentFrame()]} />;
const Movie = () => (
  <>
    <Audio src={staticFile('score.mp3')} />
    <Film frame={useCurrentFrame()} />
  </>
);
const Root = () => (
  <>
    <Composition
      id="EarthPhotoManager"
      component={Movie}
      width={1920}
      height={1080}
      durationInFrames={NFRAMES}
      fps={24}
    />
    <Composition
      id="Checkpoints"
      component={Preview}
      width={1920}
      height={1080}
      durationInFrames={previewFrames.length}
      fps={24}
    />
  </>
);
registerRoot(Root);
