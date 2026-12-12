import {serverOnly} from '../demo/FullVersionOnly';
import {mount} from '../ui/mount';
import {AdminApp} from './AdminApp';

// Demo build (no server): a friendly note instead of this page.
mount(serverOnly('The admin panel', <AdminApp />));
