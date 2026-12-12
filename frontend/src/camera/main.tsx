import {DEMO} from '../demo/mode';
import {DemoFlow} from '../try/DemoFlow';
import {mount} from '../ui/mount';
import {CameraPage} from './CameraPage';

// Demo build: no order to upload to; the photo is made in the browser (src/try).
mount(DEMO ? <DemoFlow /> : <CameraPage />);
