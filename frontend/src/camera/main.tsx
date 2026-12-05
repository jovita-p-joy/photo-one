import {StrictMode} from 'react';
import {createRoot} from 'react-dom/client';
import {CameraPage} from './CameraPage';
import '../index.css';

createRoot(document.getElementById('root')!).render(
  <StrictMode>
    <CameraPage />
  </StrictMode>,
);
