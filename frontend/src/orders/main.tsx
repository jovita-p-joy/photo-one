import {serverOnly} from '../demo/FullVersionOnly';
import {mount} from '../ui/mount';
import {OrderPage} from './OrderPage';

// Demo build (no server): a friendly note instead of this page.
mount(serverOnly('Your orders', <OrderPage />));
