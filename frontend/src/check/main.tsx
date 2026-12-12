import {serverOnly} from '../demo/FullVersionOnly';
import {mount} from '../ui/mount';
import {CheckPage} from './CheckPage';

// Demo build (no server): a friendly note instead of this page.
mount(serverOnly('Checking a photo on our server', <CheckPage />));
