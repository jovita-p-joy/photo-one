import {serverOnly} from '../demo/FullVersionOnly';
import {mount} from '../ui/mount';
import {PayPage} from './PayPage';

// Demo build (no server): a friendly note instead of this page.
mount(serverOnly('Payment', <PayPage />));
