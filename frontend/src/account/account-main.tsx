import {serverOnly} from '../demo/FullVersionOnly';
import {AccountPage} from './pages';
import {mount} from '../ui/mount';

// Demo build (no server): a friendly note instead of this page.
mount(serverOnly('Your account', <AccountPage />));
